"""AIO Sandbox Provider — orchestrates sandbox lifecycle with pluggable backends.

This provider composes:
- SandboxBackend: how sandboxes are provisioned (local container vs remote/K8s)

The provider itself handles:
- In-process caching for fast repeated access
- Idle timeout management
- Graceful shutdown with signal handling
- Mount computation (thread-specific, skills)
"""

import asyncio
import atexit
import contextlib
import contextvars
import errno
import hashlib
import inspect
import logging
import math
import re
import signal
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial, wraps
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]
    import msvcrt

from deerflow.community.warm_pool_lifecycle import (
    DEFAULT_IDLE_TIMEOUT,
    DEFAULT_REPLICAS,
    WarmPoolLifecycleMixin,
)
from deerflow.community.warm_pool_lifecycle import (
    IDLE_CHECK_INTERVAL as _SHARED_IDLE_CHECK_INTERVAL,
)
from deerflow.config import get_app_config
from deerflow.config.paths import VIRTUAL_PATH_PREFIX, SkillSandboxScope, get_paths, is_skill_sandbox_scope, join_host_path, sandbox_data_thread_id
from deerflow.config.sandbox_config import DEFAULT_RUNS_PER_SYNTH_SANDBOX, SHELL_SESSION_HEADROOM, resident_shell_sessions
from deerflow.config.sandbox_config import required_shell_sessions as sessions_per_run
from deerflow.constants import DEFAULT_SKILLS_CONTAINER_PATH
from deerflow.integrations.lark_cli import INTEGRATION_ID as LARK_CLI_INTEGRATION_ID
from deerflow.integrations.lark_cli import (
    LARK_CLI_SANDBOX_CONFIG_DIR,
    LARK_CLI_SANDBOX_DATA_DIR,
    LARK_CLI_SANDBOX_LOCKS_DIR,
    LARK_CLI_SANDBOX_RUNTIME_DIR,
    LarkBrokerCapabilityUnknownError,
    ensure_lark_cli_credential_tree,
    lark_skills_installed,
)
from deerflow.runtime.turn_phases import (
    AcquisitionSource,
    TurnPhase,
    phase_span,
    record_acquisition_source,
    record_capacity_refusal,
    record_capacity_wait,
    record_create_attempt,
    record_create_result,
    record_eviction,
    record_failed_attempt,
    record_resource_teardown,
    record_teardown_attempt,
    record_teardown_failure,
    record_teardown_refusal,
)
from deerflow.runtime.user_context import get_effective_user_id
from deerflow.sandbox.acquire_serialization import AcquireSerializer
from deerflow.sandbox.acquisition_stop import acquisition_stopped, stoppable_acquisition, wait_unless_stopped
from deerflow.sandbox.admission import ProviderAdmission
from deerflow.sandbox.exceptions import SandboxCapacityExceededError, SandboxRecoveryDeferredError, SandboxRuntimeAdmissionError, SandboxRuntimeError
from deerflow.sandbox.identity import derive_sandbox_scope_token
from deerflow.sandbox.lease import SandboxClientUnavailableError, cleanup_unheld_sandbox, discard_sandbox_lease_manager, get_sandbox_lease_manager, run_sync_lifecycle_operation
from deerflow.sandbox.sandbox import Sandbox
from deerflow.sandbox.sandbox_provider import SandboxProvider, host_owns_sandbox_shutdown
from deerflow.skills.types import SkillCategory
from deerflow.spaces.docker import StorageHostUnqualified
from deerflow.spaces.runtime_owner import StorageRuntimeUnavailable
from deerflow.utils.file_io import await_drained

from .aio_sandbox import AioSandbox
from .backend import SANDBOX_LOCAL_PROVIDER_READY_TIMEOUT, DestroyOutcome, SandboxBackend, SandboxCreationError, normalize_ready_timeout, wait_for_sandbox_ready, wait_for_sandbox_ready_async
from .local_backend import ChatMountMismatch, LocalContainerBackend, NativeSlotContainer
from .native_creation import NATIVE_CREATE_RESERVATION, NativeCreateBridge, NativeCreateHandoffs, NativeCreateUnconfirmed
from .native_removal_wait import Background, CapacityWait, KnownPending, current_capacity_wait, removal_rule
from .native_retirement import NativeRetirementScope
from .native_teardown import begin_native_lease, end_native_lease, native_cleanup
from .native_teardown_execution import destructive_scope, eligible_teardowns, finish_given_up_teardowns, recover_teardowns, removal_wait, retirement_scope
from .owner_admission import OWNER_ADMISSION, OwnerAdmissions
from .ownership import (
    OwnershipBackendError,
    RenewOutcome,
    SandboxOwnershipStore,
    compute_lease_ttl,
    generate_owner_id,
    make_sandbox_ownership_store,
    resolve_ownership_config,
)
from .quarantine import SandboxQuarantine
from .remote_backend import RemoteSandboxBackend, RemoteSandboxIncarnationGone, RemoteSandboxRuntimeEnded, _normalize_skills_container_path
from .sandbox_info import PROVENANCE_CREATED, PROVENANCE_REDISCOVERED, SandboxInfo

logger = logging.getLogger(__name__)

# Default configuration
DEFAULT_IMAGE = "enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox:latest"
DEFAULT_PORT = 8080
DEFAULT_CONTAINER_PREFIX = "deer-flow-sandbox"
# How long a container built ahead of a thread's first turn may sit unclaimed.
# Shorter than the idle timeout on purpose: a parked sandbox a turn *used* is
# a fast follow-up waiting to happen, while one nobody asked for yet is a slot
# on speculation, and the released profile has two.
DEFAULT_PREWARM_CLAIM_TIMEOUT = 300

# The run id a prewarm publishes its guessed view under. Generation 0 is the
# provisional identity: any real run supersedes it without a conflict.
PREWARM_VIEW_RUN_ID = "prewarm"
IDLE_CHECK_INTERVAL = _SHARED_IDLE_CHECK_INTERVAL
# The supported semver AIO images currently default to ten shell sessions.
# Leave lower-concurrency deployments on the image default; only override it
# when DeerFlow's configured execution capacity cannot fit.
_AIO_DEFAULT_MAX_SHELL_SESSIONS = 10

# The clock that decides whether a slow start may be made once more. Bound to a
# name so tests can drive it.
_monotonic = time.monotonic

# How long an acquisition waits for a replica slot before the budget refuses
# it. Short on purpose: the saturation this catches is the overlap at the edges
# of two turns -- one parking its container while another asks for one -- and a
# slot that is not free within a few seconds is held by work measured in
# minutes. Waiting longer would trade a refusal the person can act on for a
# spinner they cannot.
DEFAULT_CAPACITY_WAIT_TIMEOUT = 5.0
CAPACITY_WAIT_TIMEOUT_MAX = 300.0


def resolve_capacity_wait_timeout(configured: object) -> float:
    """The slot-wait budget, in seconds, for ``sandbox.capacity_wait_timeout``.

    ``None`` (the key absent) is :data:`DEFAULT_CAPACITY_WAIT_TIMEOUT`. ``0``
    is a legitimate value -- refuse immediately rather than wait -- which is
    why this is the one budget in this provider that is not required to be
    positive. Anything unusable falls back to the default rather than
    disabling the budget: the schema already refuses bad input, and a
    configuration object built without it must not be able to make the wait
    unbounded.
    """
    if configured is None:
        return DEFAULT_CAPACITY_WAIT_TIMEOUT
    try:
        budget = float(configured)
    except (TypeError, ValueError):
        return DEFAULT_CAPACITY_WAIT_TIMEOUT
    if isinstance(configured, bool) or budget != budget or budget < 0:
        return DEFAULT_CAPACITY_WAIT_TIMEOUT
    return min(budget, CAPACITY_WAIT_TIMEOUT_MAX)


def resolve_ready_timeout(configured: object) -> float:
    """The readiness budget, in seconds, for ``sandbox.ready_timeout`` = *configured*.

    ``None`` (the key absent) is the default, ``SANDBOX_LOCAL_PROVIDER_READY_TIMEOUT``.
    Anything else must be a finite positive number no larger than
    ``SANDBOX_READY_TIMEOUT_MAX``. The config schema already enforces that; the
    re-check here is what keeps a configuration object built without the schema
    from disabling the deadline.
    """
    if configured is None:
        return float(SANDBOX_LOCAL_PROVIDER_READY_TIMEOUT)
    return normalize_ready_timeout(configured)


# The caller's Stop, carried into a worker-thread acquisition. An async caller
# that runs a blocking acquisition in a thread cannot
# interrupt the thread, so it sets this event and wakes the capacity gate; the
# thread's capacity wait sees it and leaves without taking a slot, and a
# readiness wait sees it at its next probe and tears the unready container
# down. ``asyncio.to_thread``
# copies context variables into the thread, which is how the event gets there
# without threading a parameter through every acquisition layer.
_ACQUISITION_CANCELLED: ContextVar[threading.Event | None] = ContextVar(
    "deerflow_aio_acquisition_cancelled",
    default=None,
)


class _AcquisitionCancelledError(Exception):
    """A worker-thread acquisition left a capacity or readiness wait because its caller stopped."""


def _acquisition_cancelled() -> bool:
    event = _ACQUISITION_CANCELLED.get()
    return event is not None and event.is_set()


def _resolve_capacity_waiter(future: "asyncio.Future[None]") -> None:
    """Wake one event-loop capacity waiter, on its own loop.

    Written as a module function because it is handed to
    ``loop.call_soon_threadsafe`` from whichever thread freed the slot; by the
    time it runs the task may already have been cancelled or timed out, and a
    settled future must be left alone.
    """
    if not future.done():
        future.set_result(None)


class SandboxBeingDestroyedError(RuntimeError):
    """This container is being torn down, so it must not be handed out.

    Raised on the acquire path when the ownership lease is in its teardown state
    (a peer's stop), or when this instance's own cleanup of the set did not
    confirm and its retry under the reacquisition did not confirm either.
    The caller drops the container from tracking and lets the normal
    discover-or-create path provision a fresh one, rather than handing an agent a
    sandbox that is about to stop underneath it.
    """

    def __init__(self, sandbox_id: str) -> None:
        super().__init__(f"sandbox {sandbox_id} is being destroyed; its cleanup has not confirmed")
        self.sandbox_id = sandbox_id


class SandboxCleanupIncompleteError(RuntimeError):
    """An explicit destroy ran but the resource set is not confirmed absent.

    The set stays tracked, owned and pending cleanup (retried by the idle
    checker, by eviction and by the next acquisition under its id); it is
    not a freed slot and is never handed out. Raised so explicit callers --
    shutdown, the idle checker's active-idle path, cancellation rollback and
    the stale-entry destroy on reuse -- see the failure rather than a clean
    return.
    """

    def __init__(self, sandbox_id: str, outcome: DestroyOutcome, *, cause: Exception | None = None):
        detail = f"Sandbox {sandbox_id} cleanup incomplete: {outcome}"
        if cause is not None:
            detail = f"{detail} ({type(cause).__name__})"
        super().__init__(detail)
        self.sandbox_id = sandbox_id
        self.outcome = outcome


class SandboxPolicyReplacementDeferredError(RuntimeError):
    """A quarantined or incompatible sandbox cannot be replaced until it is a true orphan."""

    def __init__(self, sandbox_id: str, *, reason: str | None = None) -> None:
        detail = reason or "has an incompatible provisioning policy; replacement is deferred until its current owner releases it"
        super().__init__(f"sandbox {sandbox_id} {detail}")
        self.sandbox_id = sandbox_id


class SandboxBrokerModeUnverifiedError(RuntimeError):
    """An existing runtime lacks the attestation needed for Lark admission."""

    def __init__(self, sandbox_id: str) -> None:
        super().__init__(f"sandbox {sandbox_id} Lark broker mode is unverified; update the provisioner before retrying; the existing runtime is preserved")
        self.sandbox_id = sandbox_id


class SandboxIdentityCollisionError(RuntimeError):
    """A deterministic ID is already tracked for a different user/thread."""

    def __init__(
        self,
        sandbox_id: str,
        stored_key: tuple[str, str] | None,
        requested_key: tuple[str, str],
    ) -> None:
        super().__init__(f"sandbox ID collision for {sandbox_id}: tracked identity is {stored_key!r}, requested identity is {requested_key!r}")
        self.sandbox_id = sandbox_id


async def _run_started_acquire_worker[T](
    executor,
    func: Callable[..., T],
    /,
    *args: Any,
    **kwargs: Any,
) -> T:
    """Cancel queued acquire work, but drain a worker once it has started."""
    loop = asyncio.get_running_loop()
    done = asyncio.Event()
    context = contextvars.copy_context()
    call = partial(func, *args, **kwargs)
    worker = executor.submit(context.run, call)
    worker.add_done_callback(lambda _future: loop.call_soon_threadsafe(done.set))
    wrapped = asyncio.wrap_future(worker, loop=loop)
    try:
        return await wrapped
    except asyncio.CancelledError as cancellation:
        # Awaiting wrapped already asks the concurrent future to cancel. If it
        # was still queued, preserve the old to_thread behavior: it never runs.
        if worker.cancelled() or worker.cancel():
            raise
        # Once running, the worker cannot be stopped safely. Keep same-scope
        # serializer ownership until it settles, absorbing repeated cancellation.
        while not worker.done():
            try:
                await asyncio.shield(done.wait())
            except asyncio.CancelledError:
                continue
        try:
            worker.result()
        except Exception:
            logger.warning("Cancelled AIO acquire worker failed while draining", exc_info=True)
        raise cancellation


def _owned_acquisition(function):
    """Retain the whole acquisition, including work before slot reservation."""
    if inspect.iscoroutinefunction(function):

        @wraps(function)
        async def asynchronous(provider, *args, **kwargs):
            with provider._acquisition_producer():
                return await function(provider, *args, **kwargs)

        return asynchronous

    @wraps(function)
    def synchronous(provider, *args, **kwargs):
        with provider._acquisition_producer():
            return function(provider, *args, **kwargs)

    return synchronous


def _lock_file_exclusive(lock_file) -> None:
    if fcntl is not None:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        return

    lock_file.seek(0)
    msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)


def _try_lock_file_exclusive(lock_file) -> bool:
    """Attempt the cross-process lock once without blocking the worker thread."""
    try:
        if fcntl is not None:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:  # pragma: no cover - Windows
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise
    return True


def _unlock_file(lock_file) -> None:
    if fcntl is not None:
        fcntl.flock(lock_file, fcntl.LOCK_UN)
        return

    lock_file.seek(0)
    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)


def _open_lock_file(lock_path):
    return open(lock_path, "a", encoding="utf-8")


class SandboxSlotsBusyError(RuntimeError):
    """Every replica slot is taken and the caller declined to evict for its create."""

    def __init__(self, sandbox_id: str) -> None:
        super().__init__(f"No free sandbox slot for {sandbox_id} and eviction was not allowed")
        self.sandbox_id = sandbox_id


@dataclass(frozen=True)
class _ChatCandidate:
    provider: object = field(repr=False)
    sandbox_id: str
    client: object = field(repr=False)
    info: SandboxInfo = field(repr=False)
    container_id: str
    identity: tuple[str, str]


class AioSandboxProvider(WarmPoolLifecycleMixin[SandboxInfo], SandboxProvider):
    """Sandbox provider that manages containers running the AIO sandbox.

    Architecture:
        This provider composes a SandboxBackend (how to provision), enabling:
        - Local Docker/Apple Container mode (auto-start containers)
        - Remote/K8s mode (connect to pre-existing sandbox URL)

    Configuration options in config.yaml under sandbox:
        use: deerflow.community.aio_sandbox:AioSandboxProvider
        image: <container image>
        port: 8080                      # Base port for local containers
        container_prefix: deer-flow-sandbox
        idle_timeout: 600               # Idle timeout in seconds (0 to disable)
        replicas: 3                     # Max concurrent sandbox containers (LRU eviction when exceeded)
        thread_data_mounts: null        # null = backend auto-detection
        mounts:                         # Volume mounts for local containers
          - host_path: /path/on/host
            container_path: /path/in/container
            read_only: false
        environment:                    # Environment variables for containers
          NODE_ENV: production
          API_KEY: $MY_API_KEY
    """

    supports_agent_skill_isolation = True
    supports_lazy_agent_skill_isolation = True

    # How long `_held_teardown_lease` waits for its heartbeat thread to exit
    # before deferring the final lease release to that (still-running) thread.
    # The store's socket timeout bounds each operation, but context exit can
    # catch the heartbeat in one final refresh and must then wait for its final
    # release. Keep this above both sequential five-second operation bounds so a
    # normally timing-out refresh + release still finishes synchronously.
    _TEARDOWN_JOIN_TIMEOUT_SECONDS = 12.0

    @staticmethod
    def _positive_float(name: str, value: Any, default: float) -> float:
        try:
            resolved = float(default if value is None else value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"sandbox.{name} must be positive") from exc
        if not math.isfinite(resolved) or resolved <= 0:
            raise ValueError(f"sandbox.{name} must be positive")
        return resolved

    def __init__(self):
        self._lock = threading.Lock()
        self._sandboxes: dict[str, AioSandbox] = {}  # sandbox_id -> AioSandbox instance
        self._sandbox_infos: dict[str, SandboxInfo] = {}  # sandbox_id -> SandboxInfo (for destroy)
        self._thread_sandboxes: dict[tuple[str, str], str] = {}  # (user_id, thread_id) -> sandbox_id
        self._acquire_serializer: AcquireSerializer[tuple[str, str]] = AcquireSerializer(thread_name_prefix="aio-sandbox-lock-wait")
        # Lock waiters can block every serializer worker on one hot key. Work
        # performed *after* a key is held must therefore use a separate pool:
        # submitting it behind those waiters makes the holder wait for workers
        # that are themselves waiting for the holder to release the key.
        self._acquire_worker_executor = ThreadPoolExecutor(thread_name_prefix="aio-sandbox-owned-worker")
        # Lazily started, with admission bounded to one speculative job and no
        # queue. Cold prewarms cannot consume real acquisition or default workers.
        self._prewarm_executor: ThreadPoolExecutor | None = None
        self._prewarm_future: Future[str | None] | None = None
        self._prewarm_stop: threading.Event | None = None
        self._prewarm_closed = False
        self._last_activity: dict[str, float] = {}  # sandbox_id -> last activity timestamp
        # Warm pool: released sandboxes whose containers are still running.
        # Maps sandbox_id -> (SandboxInfo, release_timestamp).
        # Containers here can be reclaimed quickly (no cold-start) or destroyed
        # when replicas capacity is exhausted.
        self._warm_pool: dict[str, tuple[SandboxInfo, float]] = {}
        self._active_sandbox_identity: dict[str, tuple[str, str] | None] = {}
        self._warm_pool_identity: dict[str, tuple[str, str] | None] = {}
        # sandbox_id -> when reconciliation first saw it running with no lease.
        # Gates adoption behind a recovery grace (see _adoptable_after_grace).
        self._unowned_since: dict[str, float] = {}
        # The two halves of same-process exclusion. The ownership store excludes
        # peers and nothing else — `claim()` and `take()` both succeed against
        # our own lease by design — so `del:` says nothing to this process's own
        # threads. See _reserve_local_teardown / _acquire_epoch.
        self._local_teardown: set[str] = set()
        # Warm entries whose last destroy did not establish the set absent
        # (failed, partial or unobservable), keyed to that outcome. They stay
        # in `_warm_pool` -- owned, counted against the replica budget and
        # renewed -- but are never handed out; every path that would use or
        # free the slot retries the cleanup first.
        self._cleanup_pending: dict[str, DestroyOutcome] = {}
        # Containers this process has started and is still waiting on. The
        # readiness wait is the one long window in which a running container is
        # neither tracked nor warm; see _mark_starting.
        self._starting: set[str] = set()
        self._native_creation = None
        self._native_start_reservations = {}
        # Event-loop waiters for a replica slot: (loop, future) pairs woken
        # from whichever thread frees one. The sync half of the same wait is
        # the condition in `_capacity_gate`; both are signalled together by
        # `_slot_freed_locked`, because a slot can be freed by a worker thread
        # (a reaper, a teardown) and wanted by the event loop, or the reverse.
        self._capacity_async_waiters: list[tuple[Any, Any]] = []
        # Containers built ahead of a thread's first turn and not yet claimed
        # by one: sandbox id -> the parked SandboxInfo object (see the prewarm
        # section for why the object and not a timestamp). A claim pops the
        # entry, so the short prewarm reaper never touches a container a turn
        # has used.
        self._prewarmed_unclaimed: dict[str, SandboxInfo] = {}
        self._acquire_epoch: dict[str, int] = {}
        self._acquire_epoch_counter = 0
        self._acquire_inflight: dict[str, int] = {}
        self._shutdown_called = False
        # Unlike `_shutdown_called`, a failed teardown never reopens admission.
        self._admission_closed = False
        self._cleanup_retry_ids: set[str] = set()
        self._idle_checker_stop = threading.Event()
        self._idle_checker_thread: threading.Thread | None = None
        self._renewal_stop = threading.Event()
        self._renewal_thread: threading.Thread | None = None
        self._prewarm_reaper_stop = threading.Event()
        self._prewarm_reaper_thread: threading.Thread | None = None
        # Per-instance id used for cross-instance sandbox ownership leases (#4206).
        self._owner_id = generate_owner_id()

        self._config = self._load_config()
        self._ownership_config = resolve_ownership_config(self._config.get("ownership"), stream_bridge=self._config.get("stream_bridge"))
        self._ownership: SandboxOwnershipStore = make_sandbox_ownership_store(self._ownership_config, owner_id=self._owner_id)
        if not self._ownership.supports_cross_process:
            # Peers cannot see these leases, so every container looks like an
            # orphan to them. Say so once rather than letting #4206 resurface
            # silently on a multi-worker deployment that never set the config.
            logger.warning(
                "Sandbox ownership store cannot coordinate across processes (sandbox.ownership.type: %s). "
                "Safe for a single gateway instance only — multi-worker / load-balanced gateways sharing a "
                "container backend must set sandbox.ownership.type: redis, or peers will adopt and idle-destroy "
                "each other's live sandboxes (#4206).",
                self._ownership_config.type,
            )
        self._backend: SandboxBackend = self._create_backend()
        self._managed_runtime_required = self._managed_pool_required()

        # Register shutdown handler
        atexit.register(self.shutdown)
        self._register_or_defer_signal_handlers()

        # Reconcile orphaned containers from previous process lifecycles
        self._reconcile_orphans()

        # Renewal is independent of idle cleanup: an owner must keep proving it is
        # alive even when the idle reaper is disabled, or peers adopt its live
        # containers once the lease lapses (idle_timeout: 0 is a supported config).
        self._start_lease_renewal()

        # The prewarm claim clock is independent of idle cleanup for the same
        # reason: idle_timeout: 0 disables the idle checker, and an abandoned
        # prewarm would then hold a slot forever instead of for claim_timeout.
        self._start_prewarm_reaper()

        # Start idle checker if enabled
        if self._config.get("idle_timeout", DEFAULT_IDLE_TIMEOUT) > 0:
            self._start_idle_checker()

    @property
    def uses_personal_and_shared_mounts(self) -> bool:
        # The provisioner can share thread data but omits these two extra binds.
        return isinstance(self._backend, LocalContainerBackend)

    @property
    def uses_thread_data_mounts(self) -> bool:
        """Whether thread workspace/uploads/outputs are visible via mounts.

        Local container backends bind-mount the thread data directories, so files
        written by the gateway are already visible when the sandbox starts.
        Remote backends may require explicit file sync. Operators can override
        this detection when gateway and remote sandboxes share the same storage.
        """
        override = self._config.get("thread_data_mounts")
        if override is not None:
            return override
        return isinstance(self._backend, LocalContainerBackend)

    # ── Factory methods ──────────────────────────────────────────────────

    def _create_backend(self) -> SandboxBackend:
        """Create the appropriate backend based on configuration.

        Selection logic (checked in order):
        1. ``provisioner_url`` set → RemoteSandboxBackend (provisioner mode)
              Provisioner dynamically creates Pods + Services in k3s.
        2. Default → LocalContainerBackend (local mode)
              Local provider manages container lifecycle directly (start/stop).
        """
        provisioner_url = self._config.get("provisioner_url")
        configured_api_key = str(self._config.get("provisioner_api_key") or "").strip()
        if not provisioner_url and configured_api_key:
            logger.warning(
                "sandbox.provisioner_api_key is set but sandbox.provisioner_url is empty; "
                "AioSandboxProvider will use local container sandboxes instead of provisioner "
                "Pods; local sandboxes need a Docker or Apple Container runtime. If provisioner mode "
                "was intended, check the spelling of sandbox.provisioner_url, then restart the "
                "Gateway after correcting it (rerun the launcher for Docker Compose so it "
                "applies provisioner mode); if local mode is intended, remove "
                "sandbox.provisioner_api_key."
            )
        if provisioner_url:
            if self.sandbox_network_mode() != "open":
                raise RuntimeError("sandbox.network restricted modes are currently supported only by the local Docker AIO backend")
            logger.info(f"Using remote sandbox backend with provisioner at {provisioner_url}")
            api_key = self._config.get("provisioner_api_key", "")
            return RemoteSandboxBackend(
                provisioner_url=provisioner_url,
                api_key=api_key,
                max_shell_sessions=self._config.get("max_shell_sessions"),
                max_bash_sessions=self._config.get("max_bash_sessions", 50),
                required_shell_sessions=self._config.get("required_shell_sessions", 0),
                environment=self._config.get("environment"),
            )

        logger.info("Using local container sandbox backend")
        return LocalContainerBackend(
            image=self._config["image"],
            base_port=self._config["port"],
            container_prefix=self._config["container_prefix"],
            config_mounts=self._config["mounts"],
            environment=self._config["environment"],
            network_config=self._config["network"],
            required_shell_sessions=self._config.get("required_shell_sessions", 0),
            max_runs_per_synth_sandbox=self._config.get("max_runs_per_synth_sandbox", DEFAULT_RUNS_PER_SYNTH_SANDBOX),
        )

    # ── Configuration ────────────────────────────────────────────────────

    def _load_config(self) -> dict:
        """Load sandbox configuration from app config."""
        config = get_app_config()
        sandbox_config = config.sandbox

        idle_timeout = getattr(sandbox_config, "idle_timeout", None)
        replicas = getattr(sandbox_config, "replicas", None)
        configured_skills_path = getattr(
            getattr(config, "skills", None),
            "container_path",
            None,
        )
        if not isinstance(configured_skills_path, str):
            configured_skills_path = DEFAULT_SKILLS_CONTAINER_PATH

        # $VARS in config.yaml are already resolved by AppConfig.resolve_env_variables;
        # resolving again would rewrite a secret that itself starts with $.
        environment = dict(sandbox_config.environment or {})
        command_timeout = self._positive_float(
            "bash_command_timeout",
            getattr(sandbox_config, "bash_command_timeout", None),
            AioSandbox._DEFAULT_HARD_TIMEOUT,
        )
        max_running_subagents = int(getattr(getattr(config, "subagent_runtime", None), "max_running", 3))
        try:
            max_bash_sessions = int(environment.get("AIO_BASH_MAX_SESSIONS", "50"))
        except (TypeError, ValueError) as exc:
            raise ValueError("sandbox.environment.AIO_BASH_MAX_SESSIONS must be a positive integer") from exc
        if max_bash_sessions <= 0:
            raise ValueError("sandbox.environment.AIO_BASH_MAX_SESSIONS must be a positive integer")
        # Explicitly configure the same budget used by client admission. Bash
        # and persistent Shell have independent server-side session pools.
        environment["AIO_BASH_MAX_SESSIONS"] = str(max_bash_sessions)
        # Reserve one persistent shell and one snapshot control per execution,
        # plus a separate abort control. AIO may otherwise evict a live shell.
        required_shell_sessions = sessions_per_run(max_running_subagents)
        configured_shell_sessions = environment.get("MAX_SHELL_SESSIONS")
        if configured_shell_sessions is None:
            max_shell_sessions = required_shell_sessions if required_shell_sessions > _AIO_DEFAULT_MAX_SHELL_SESSIONS else None
            if max_shell_sessions is not None:
                environment["MAX_SHELL_SESSIONS"] = str(max_shell_sessions)
        else:
            try:
                max_shell_sessions = int(configured_shell_sessions)
            except (TypeError, ValueError) as exc:
                raise ValueError("sandbox.environment.MAX_SHELL_SESSIONS must be a positive integer") from exc
            if max_shell_sessions < required_shell_sessions:
                raise ValueError(f"sandbox.environment.MAX_SHELL_SESSIONS must be at least 2 * subagent_runtime.max_running + {SHELL_SESSION_HEADROOM} ({required_shell_sessions} for the current configuration)")

        runs = getattr(sandbox_config, "max_runs_per_synth_sandbox", DEFAULT_RUNS_PER_SYNTH_SANDBOX)
        resident_shell_sessions(runs, required_shell_sessions, max_shell_sessions or 0)

        return {
            "image": sandbox_config.image or DEFAULT_IMAGE,
            "python_libraries_profile": getattr(sandbox_config, "python_libraries_profile", None),
            "port": sandbox_config.port or DEFAULT_PORT,
            "container_prefix": sandbox_config.container_prefix or DEFAULT_CONTAINER_PREFIX,
            "idle_timeout": idle_timeout if idle_timeout is not None else DEFAULT_IDLE_TIMEOUT,
            "command_timeout": command_timeout,
            "prewarm_claim_timeout": getattr(sandbox_config, "prewarm_claim_timeout", None),
            "ready_timeout": resolve_ready_timeout(getattr(sandbox_config, "ready_timeout", None)),
            "capacity_wait_timeout": resolve_capacity_wait_timeout(getattr(sandbox_config, "capacity_wait_timeout", None)),
            "replicas": replicas if replicas is not None else DEFAULT_REPLICAS,
            "mounts": sandbox_config.mounts or [],
            "thread_data_mounts": getattr(sandbox_config, "thread_data_mounts", None),
            "environment": environment,
            "max_shell_sessions": max_shell_sessions,
            "max_bash_sessions": max_bash_sessions,
            "required_shell_sessions": required_shell_sessions,
            "max_runs_per_synth_sandbox": runs,
            "network": sandbox_config.network.model_dump(),
            "ownership": getattr(sandbox_config, "ownership", None),
            # A redis stream bridge means the deployment is multi-instance, which
            # is what the ownership store must default to. Read the same source
            # the bridge's own resolver reads, not just its env var.
            "stream_bridge": getattr(config, "stream_bridge", None),
            # provisioner URL for dynamic pod management (e.g. http://provisioner:8002)
            "provisioner_url": getattr(sandbox_config, "provisioner_url", None) or "",
            "provisioner_api_key": getattr(sandbox_config, "provisioner_api_key", None) or "",
            "skills_container_path": _normalize_skills_container_path(
                configured_skills_path,
            ),
        }

    @property
    def python_libraries_profile(self) -> str | None:
        """Keep prompt guidance tied to the same startup snapshot as the image."""
        return self._config.get("python_libraries_profile")

    def sandbox_network_mode(self) -> str:
        return str(self._config.get("network", {}).get("mode", "open"))

    def sandbox_network_temporary_grant_ttl(self) -> int:
        return int(self._config.get("network", {}).get("temporary_grant_ttl", 300))

    def sandbox_ready_timeout(self) -> float:
        """The readiness budget, in seconds, every cold start on this provider gets.

        Both acquisition paths (sync and async) wait exactly this long for a new
        container's ``/v1/sandbox`` and destroy it, under the ownership fences,
        when the budget runs out. Re-validated on every read so that no
        configuration object can make it zero, negative or non-finite.
        """
        return resolve_ready_timeout(self._config.get("ready_timeout"))

    def sandbox_capacity_wait_timeout(self) -> float:
        """How long an acquisition may wait for a replica slot, in seconds.

        Re-validated on every read for the same reason as the readiness
        budget: no configuration object may make this wait unbounded.
        """
        return resolve_capacity_wait_timeout(self._config.get("capacity_wait_timeout"))

    def consume_network_policy_events(self, sandbox_id: str) -> list[dict[str, object]]:
        if not isinstance(self._backend, LocalContainerBackend):
            return []
        return self._backend.consume_network_policy_events(sandbox_id)

    def deny_pending_network_policy_events(self, sandbox_id: str) -> bool:
        if not isinstance(self._backend, LocalContainerBackend):
            return True
        return self._backend.deny_pending_network_policy_events(sandbox_id)

    def network_policy_request_pending(self, sandbox_id: str, request_id: str) -> bool:
        return isinstance(self._backend, LocalContainerBackend) and self._backend.network_policy_request_pending(sandbox_id, request_id)

    def resident_network_decision(self, sandbox_id: str, request_id: str, decision: str, *, action: str) -> str:
        if not isinstance(self._backend, LocalContainerBackend) or not self._pool_runtime_current():
            raise RuntimeError("Resident network policy is unavailable")
        return self._backend.resident_network_decision(sandbox_id, request_id, decision, action=action)

    def decide_network_policy_request(self, sandbox_id: str, request_id: str, decision: str) -> bool:
        if not isinstance(self._backend, LocalContainerBackend):
            return False
        return self._backend.decide_network_policy_request(sandbox_id, request_id, decision)

    # ── Cross-instance ownership leases ───────────────────────────────────

    def _publish_ownership(self, sandbox_id: str) -> None:
        """Take responsibility for *sandbox_id* on the acquire path.

        Takes over from whichever instance served this thread last — the
        container is deterministic per (user, thread), so a turn routing here is
        a legitimate handover. The previous owner's next renewal reports LOST and
        it stops tracking the container without touching it.

        Deliberately **not** fail-open. Swallowing the error and handing the
        sandbox out anyway would leave it unowned while in active use, so a peer
        would see an orphan and reap it — the exact failure this store exists to
        stop. Callers must let this propagate.

        The intent mark is published **before** the round trip, and that ordering
        is the point. ``take()`` makes the takeover durable before it returns —
        on redis the server has committed the SET while the reply is still in
        flight — so bumping the epoch afterwards leaves a window where the store
        already says the container is ours but the guard still reads as though it
        were not. A renewal holding an older ``LOST`` walks straight through it,
        drops the maps, and closes the client this call is about to hand back, so
        acquire returns an id the provider no longer tracks and ``get()`` answers
        ``None``. A guard must become visible no later than the transition it
        guards; the epoch alone cannot, because it can only be written after the
        call that performs the transition returns.

        So the two marks cover the two halves and are both needed: the intent
        mark covers "an acquire is mid-flight", the epoch covers "an acquire
        completed since you decided".

        Raises:
            SandboxBeingDestroyedError: a peer is tearing this container down, so
                it must not be handed to an agent (the destroy → re-acquire race).
            OwnershipBackendError: ownership could not be published.
        """
        with self._lock:
            self._acquire_inflight[sandbox_id] = self._acquire_inflight.get(sandbox_id, 0) + 1
        try:
            if not self._ownership.take(sandbox_id):
                raise SandboxBeingDestroyedError(sandbox_id)
            with self._lock:
                self._acquire_epoch_counter += 1
                self._acquire_epoch[sandbox_id] = self._acquire_epoch_counter
        finally:
            # A count rather than a set: acquires for one id are serialized by
            # the per-thread lock today, so a set would be equivalent — but that
            # is an assumption about a caller two layers up, and if it ever
            # stopped holding, a set would be cleared by the first finisher and
            # silently reopen this window. Counting removes the assumption.
            with self._lock:
                remaining = self._acquire_inflight.get(sandbox_id, 0) - 1
                if remaining > 0:
                    self._acquire_inflight[sandbox_id] = remaining
                else:
                    self._acquire_inflight.pop(sandbox_id, None)

    # ── Same-process exclusion (the half the store does not provide) ───────
    #
    # A lease excludes *peers*: `claim()` succeeds against our own `own:` lease
    # by design (that is what lets a destroy path claim what it already owns),
    # and `take()` succeeds against it too. So between this process's reaper
    # threads — idle checker, renewal, eviction — and its own acquire path, the
    # store provides **no exclusion at all**. Every reaper decides outside
    # `self._lock` (a store round trip must not be held under the lock that
    # guards every acquire), so each one acts on a decision an acquire may
    # already have invalidated. The two helpers below are that missing half, one
    # per direction:
    #
    #   reaping  — we are about to stop/drop it, so nothing may promote it:
    #              reserve it, and make every promote path honour the reservation
    #              exactly as it honours a peer's `del:`.
    #   forgetting — a peer legitimately owns it and must win, so the promote is
    #              the thing to detect: compare the acquire epoch we decided on.

    # ── The replica budget ───────────────────────────────────────────────
    #
    # `replicas` is a hard budget, not a soft cap, because what backs it is
    # memory the deployment does not have: the released Compose profile sums
    # its in-VM limits to exactly the guest's RAM at two concurrent sandboxes,
    # so a third is not slower, it is an OOM kill of whatever the kernel scores
    # highest -- which is rarely the sandbox that overshot.
    #
    # Four rules make that budget hold, and all four are properties of the one
    # reservation below rather than checks spread over the call paths:
    #
    #   Reserve before any container work. The reservation is `_starting`, the
    #   same set reconciliation and lease renewal already honour, taken in the
    #   same critical section that reads the count -- so two threads cannot
    #   both see the last slot. Checking and then marking is the window, not a
    #   narrower version of it.
    #
    #   Count real resource sets. Active containers, parked ones, sets whose
    #   destroy did not confirm absence (quarantined into the warm pool for
    #   exactly this reason) and reservations, all of them. A map entry that
    #   names no container would make the budget pass on the defect it exists
    #   to stop.
    #
    #   Reuse never spends a second slot. Every reuse path -- in-process,
    #   warm reclaim, backend discovery -- returns before
    #   this, because the container it hands back is already counted.
    #
    #   A live turn is never evicted for capacity. Only warm entries are
    #   eviction candidates, and a refusal is the answer when there are none.
    #
    # The wait is what keeps the common case off that refusal: saturation is
    # usually two turns overlapping at their edges, and one of them is about
    # to park. It is bounded (`sandbox.capacity_wait_timeout`, five seconds by
    # default), cancellable on the async path, and ends in a typed retryable
    # outcome rather than a create.

    def _capacity_gate(self) -> threading.Condition:
        """The condition a waiting acquisition sleeps on, bound to ``self._lock``.

        Bound lazily, and rebound if the lock object itself is replaced, so a
        sleeper and a waker always meet on the same lock: a condition built
        against a stale lock either refuses to notify or never wakes anyone,
        and both failures are silent. Callers hold ``self._lock``, which is
        also what makes building it here race-free.
        """
        gate = getattr(self, "_capacity_gate_cond", None)
        if gate is None or getattr(self, "_capacity_gate_lock", None) is not self._lock:
            gate = threading.Condition(self._lock)
            self._capacity_gate_cond = gate
            self._capacity_gate_lock = self._lock
        return gate

    def _wake_capacity_waiters_locked(self) -> None:
        """A slot may now be obtainable; wake everything waiting for one.

        Two different events reach here, and missing either one turns the
        bounded wait into a flat latency tax:

        * a counted set went away, so there is room; and
        * a set became *evictable* -- a turn ended and parked its container.
          Parking frees no slot (the container is still there, still counted),
          but the waiter's next pass can now evict it, which is the whole case
          the wait exists for: two turns overlapping at their edges, one of
          them about to finish.

        Called under the lock that guards the counted state, so a waiter's "is
        there room?" and this "look again" cannot cross. Waking spuriously is
        harmless -- a woken waiter re-reads everything -- so the call sites err
        towards notifying.
        """
        self._capacity_changes = getattr(self, "_capacity_changes", 0) + 1
        try:
            self._capacity_gate().notify_all()
        except RuntimeError:
            # A test may swap `_lock` for a mock between the bind and the
            # notify. Losing a wake-up costs a waiter the rest of its bounded
            # budget; raising here would cost a teardown.
            logger.debug("Could not wake sandbox capacity waiters", exc_info=True)
        waiters = getattr(self, "_capacity_async_waiters", None) or []
        self._capacity_async_waiters = []
        for loop, future in waiters:
            try:
                loop.call_soon_threadsafe(_resolve_capacity_waiter, future)
            except RuntimeError:
                # Its loop is closed; the task that registered it is gone.
                continue

    def _wake_stopped_acquisition(self) -> None:
        """Wake a worker-thread capacity wait so it reads its caller's Stop.

        A provider assembled without its state has no gate and no waiter, and a
        Stop must never fail on the way to its cleanup, so there is nothing to
        wake then.
        """
        lock = getattr(self, "_lock", None)
        if lock is None:
            return
        with lock:
            self._wake_capacity_waiters_locked()

    def _await_capacity_slot(self) -> "asyncio.Future[None]":
        """Register this task's wake-up *before* it checks the count.

        Registration precedes the check on purpose: a slot freed between a
        check and a wait is the lost wake-up that turns a five-second budget
        into a five-second stall with a free slot sitting there. Callers hold
        ``self._lock``.
        """
        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()
        waiters = getattr(self, "_capacity_async_waiters", None)
        if waiters is None:
            waiters = self._capacity_async_waiters = []
        waiters.append((loop, future))
        return future

    def _forget_capacity_waiter(self, future: "asyncio.Future[None]") -> None:
        with self._lock:
            waiters = getattr(self, "_capacity_async_waiters", None) or []
            self._capacity_async_waiters = [entry for entry in waiters if entry[1] is not future]

    def _counted_slots_locked(self) -> tuple[int, int, int, int]:
        """``(replicas, active, parked, reserved)`` as the budget counts them."""
        replicas = int(self._config.get("replicas", DEFAULT_REPLICAS))
        bridge = getattr(self, "_native_creation", None)
        extra = 0
        if isinstance(bridge, NativeCreateBridge):
            known = {info.container_id for info in self._sandbox_infos.values() if info.container_id}
            known.update(info.container_id for info, _parked in self._warm_pool.values() if info.container_id)
            starting = {sandbox_id: token for sandbox_id, token in getattr(self, "_native_start_reservations", {}).items() if sandbox_id in self._starting}
            extra = bridge.handoffs.extra_slots_locked(starting=starting, known_container_ids=known)
            extra += bridge.teardowns.extra_slots_locked(known_container_ids=known)
            extra += bridge.residents.extra_slots_locked(known_claims=self.external_native_claims())
        return replicas, self._active_count_locked(), len(self._warm_pool), len(self._starting) + extra + self.external_slots()

    def external_slots(self) -> int:
        """Host-owned reservations; callback runs under the metadata lock."""
        return 0

    def external_native_claims(self):
        """Host-owned detached correlations, read under the metadata lock only."""
        return frozenset()

    def evict_external(self) -> bool:
        """Ask the host to contain an idle environment, outside the lock."""
        return False

    def external_changed(self, change: Callable[[], None]) -> None:
        """Publish a synchronous, memory-only host change and wake admissions."""
        with self._lock:
            change()
            self._wake_capacity_waiters_locked()

    def _try_reserve_slot_locked(self, sandbox_id: str) -> bool:
        """Take a replica slot for *sandbox_id*, or report that there is none.

        Raises:
            SandboxBeingDestroyedError: the id is reserved for teardown here,
                the same refusal ``_mark_starting`` makes and for the same
                reason -- creating under a name being stopped either collides
                with the container mid-stop or starts a generation the
                reaper's retry cannot tell apart.
        """
        self._require_runtime_admission()
        if self._being_torn_down_locally(sandbox_id):
            raise SandboxBeingDestroyedError(sandbox_id)
        if sandbox_id in self._starting:
            # Already reserved by this acquisition; re-entering must not take
            # a second slot for the same container. This reads as one
            # reservation rather than a count because at most one acquisition
            # in this process is ever in flight for a given id: acquisitions
            # for one thread key are serialized by `_acquire_serializer`, and
            # the create path holds the per-id file lock across the whole
            # attempt. If either of those ever stops holding, this has to
            # become a refcount -- the first `_unmark_starting` would
            # otherwise hand the slot away while the second attempt is still
            # using it.
            return True
        replicas, active, parked, reserved = self._counted_slots_locked()
        if active + parked + reserved >= replicas:
            return False
        self._starting.add(sandbox_id)
        self._record_start_admission_locked(sandbox_id)
        return True

    def _capacity_refusal(self, sandbox_id: str, *, waited: float) -> SandboxCapacityExceededError:
        with self._lock:
            replicas, active, parked, reserved = self._counted_slots_locked()
        logger.warning(
            "Refusing to create sandbox %s: all %s replica slots are in use (active=%s parked=%s reserved=%s) and none came free in %.1fs",
            sandbox_id,
            replicas,
            active,
            parked,
            reserved,
            waited,
        )
        return SandboxCapacityExceededError(
            "This deployment is already running as many sandboxes as it has room for",
            active=active,
            warm=parked,
            reserved=reserved,
            replicas=replicas,
            retry_after_seconds=max(self.sandbox_capacity_wait_timeout(), 1.0),
        )

    def _admit_create(self, sandbox_id: str, *, allow_eviction: bool) -> None:
        """Reserve a replica slot for *sandbox_id*, or refuse the create.

        The single admission decision both create paths make. Duplicating it
        per path is what let the async one drift into having no budget at all:
        two concurrent async creates each read the count, each found room, and
        each created.

        ``allow_eviction`` is the difference between a turn and a prewarm. A
        turn may stop somebody's parked container for its slot and may wait for
        one; a prewarm may do neither, because trading a container a thread
        will reclaim for one nobody has asked for yet is a trade against the
        person at the keyboard. A prewarm therefore gets the fast refusal
        (``SandboxSlotsBusyError``) its caller already handles.

        Raises:
            SandboxBeingDestroyedError: the id is reserved for teardown here.
            SandboxSlotsBusyError: no slot, and the caller declined to wait.
            SandboxCapacityExceededError: no slot came free within the budget.
        """
        started = time.monotonic()
        deadline = started + (self.sandbox_capacity_wait_timeout() if allow_eviction else 0.0)
        waiting = False
        with ExitStack() as measured:
            removal = measured.enter_context(removal_rule(CapacityWait(deadline, lambda: _acquisition_cancelled() or self._shutdown_begun(), immediate=deadline <= started)))
            while True:
                if _acquisition_cancelled():
                    # Checked before reserving, so a stopped caller never
                    # holds a slot, and a late refusal never replaces the Stop.
                    raise _AcquisitionCancelledError(sandbox_id)
                with self._lock:
                    if self._shutdown_begun():
                        raise RuntimeError("Sandbox provider is shut down")
                    if self._try_reserve_slot_locked(sandbox_id):
                        return
                    seen = getattr(self, "_capacity_changes", 0)
                if not allow_eviction:
                    raise SandboxSlotsBusyError(sandbox_id)
                # Outside the lock: a stop is a container round trip, and the
                # lock guards every acquire path in this process. Re-checked
                # first: a stopped caller must not evict a thread's parked
                # sandbox for a slot it will never use.
                if _acquisition_cancelled():
                    raise _AcquisitionCancelledError(sandbox_id)
                if self._evict_oldest_warm(exclude=sandbox_id) is not None:
                    continue
                with self._lock:
                    if _acquisition_cancelled():
                        raise _AcquisitionCancelledError(sandbox_id)
                    if self._shutdown_begun():
                        raise RuntimeError("Sandbox provider is shut down")
                    if self._try_reserve_slot_locked(sandbox_id):
                        return
                if self.evict_external():
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    record_capacity_refusal()
                    raise self._capacity_refusal(sandbox_id, waited=time.monotonic() - started)
                waiting = waiting or self._open_capacity_wait_span(measured, sandbox_id)
                if removal.removing and self._evict_when_removed(removal, seen) is not None:
                    continue
                with self._lock:
                    # Re-checked here, in the same critical section as the
                    # wait: between the check at the top of the loop and this
                    # point a slot may have come free, and sleeping through it
                    # would spend the whole budget for nothing.
                    if _acquisition_cancelled():
                        raise _AcquisitionCancelledError(sandbox_id)
                    if self._shutdown_begun():
                        raise RuntimeError("Sandbox provider is shut down")
                    if self._try_reserve_slot_locked(sandbox_id):
                        return
                    # A wake during the eviction above reached nobody asleep here.
                    remaining = deadline - time.monotonic()
                    if remaining > 0 and seen == getattr(self, "_capacity_changes", 0):
                        self._capacity_gate().wait(remaining)

    async def _admit_create_async(self, sandbox_id: str) -> None:
        """``_admit_create`` for the event loop: same decision, awaited wait.

        The counting and the eviction are blocking work and are offloaded; the
        wait itself is an awaited future, so a ``Stop`` during it ends the
        acquisition at once and leaves no reservation behind, rather than
        sitting out the budget. The layers above drain a cancelled acquisition
        instead of cancelling it, so the Stop arrives as the signal of
        ``acquisition_stop`` as well as a cancellation of this task.

        No ``allow_eviction`` here, unlike the sync form: the only caller that
        declines to evict or wait is the prewarm, which is synchronous. The
        parameter would be a branch nothing takes and nothing tests.
        """
        started = time.monotonic()
        deadline = started + self.sandbox_capacity_wait_timeout()
        waiting = False
        cancelled = threading.Event()
        with ExitStack() as measured:
            removal = measured.enter_context(removal_rule(CapacityWait(deadline, lambda: cancelled.is_set() or acquisition_stopped() or self._shutdown_begun(), immediate=deadline <= started)))
            while True:
                waiter: asyncio.Future[None] | None = None
                with self._lock:
                    self._check_async_capacity_admission_locked()
                    if self._try_reserve_slot_locked(sandbox_id):
                        return
                    seen = getattr(self, "_capacity_changes", 0)
                    remaining = deadline - time.monotonic()
                    if remaining > 0:
                        # Registered before the lock is dropped, so a slot
                        # freed while we evict or measure cannot be missed.
                        waiter = self._await_capacity_slot()
                try:
                    if await run_sync_lifecycle_operation(self._evict_oldest_warm, exclude=sandbox_id, _on_cancel=cancelled.set) is not None:
                        continue
                    with self._lock:
                        self._check_async_capacity_admission_locked()
                        if self._try_reserve_slot_locked(sandbox_id):
                            return
                    if await run_sync_lifecycle_operation(self.evict_external, _on_cancel=cancelled.set):
                        continue
                    if waiter is None:
                        record_capacity_refusal()
                        raise self._capacity_refusal(sandbox_id, waited=time.monotonic() - started)
                    waiting = waiting or self._open_capacity_wait_span(measured, sandbox_id)
                    if removal.removing and await run_sync_lifecycle_operation(self._evict_when_removed, removal, seen, _on_cancel=cancelled.set) is not None:
                        continue
                    remaining = deadline - time.monotonic()
                    if remaining > 0:
                        await wait_unless_stopped(waiter, remaining)
                finally:
                    if waiter is not None:
                        self._forget_capacity_waiter(waiter)

    def _check_async_capacity_admission_locked(self) -> None:
        task = asyncio.current_task()
        if (task is not None and task.cancelling()) or acquisition_stopped():
            raise asyncio.CancelledError
        if self._shutdown_begun():
            raise RuntimeError("Sandbox provider is shut down")
        self._require_runtime_admission()

    async def admit_external_async(self, key: str, reserve: Callable[[], None], *, wait: bool, is_reserved: Callable[[], bool] | None = None, deadline: float | None = None) -> None:
        """Share the native/chat budget with a host-owned reservation.

        The predicate and reservation run under the provider metadata lock;
        both must be synchronous, memory-only and non-reentrant. Checking the
        exact host key before counting makes concurrent same-Home admission
        idempotent, including when another caller reserves during eviction.
        Physical eviction and its host decisions run outside that lock.
        """
        self._require_runtime_admission()
        started = time.monotonic()
        if deadline is None or not wait:
            deadline = started + (self.sandbox_capacity_wait_timeout() if wait else 0.0)
        waiting = False
        # A zero budget still admits immediately and retains no-wait eviction.
        # Once a timed attempt finds capacity full, no retry may cross its deadline.
        attempted = False
        expired = False

        def try_reserve_locked() -> bool:
            nonlocal attempted, expired
            self._check_async_capacity_admission_locked()
            if attempted and deadline > started and time.monotonic() >= deadline:
                expired = True
                return False
            attempted = True
            if is_reserved is not None and is_reserved():
                return True
            replicas, active, parked, reserved = self._counted_slots_locked()
            if active + parked + reserved >= replicas:
                return False
            reserve()
            return True

        cancelled = threading.Event()
        with ExitStack() as measured:
            removal = measured.enter_context(removal_rule(CapacityWait(deadline, lambda: cancelled.is_set() or acquisition_stopped() or self._shutdown_begun(), immediate=deadline <= started)))
            while True:
                waiter: asyncio.Future[None] | None = None
                with self._lock:
                    if try_reserve_locked():
                        return
                    if expired:
                        break
                    seen = getattr(self, "_capacity_changes", 0)
                    if deadline > time.monotonic():
                        waiter = self._await_capacity_slot()
                try:
                    if await run_sync_lifecycle_operation(self._evict_oldest_warm, exclude=key, _on_cancel=cancelled.set) is not None:
                        continue
                    with self._lock:
                        if try_reserve_locked():
                            return
                        if expired:
                            break
                    if await run_sync_lifecycle_operation(self.evict_external, _on_cancel=cancelled.set):
                        continue
                    # Even a no-wait caller must observe a reservation made
                    # during the eviction awaits before returning a refusal.
                    with self._lock:
                        if try_reserve_locked():
                            return
                    remaining = deadline - time.monotonic()
                    if waiter is None or remaining <= 0:
                        break
                    waiting = waiting or self._open_capacity_wait_span(measured, key)
                    if removal.removing and await run_sync_lifecycle_operation(self._evict_when_removed, removal, seen, _on_cancel=cancelled.set) is not None:
                        continue
                    remaining = deadline - time.monotonic()
                    if remaining > 0:
                        await wait_unless_stopped(waiter, remaining)
                finally:
                    if waiter is not None:
                        self._forget_capacity_waiter(waiter)
            record_capacity_refusal()
            raise self._capacity_refusal(key, waited=time.monotonic() - started)

    def _open_capacity_wait_span(self, measured: ExitStack, sandbox_id: str) -> bool:
        """Open the wait's span and count it. Returns ``True``, the new flag.

        One span even when the admission loop goes round several times: a
        phase name opened twice in a turn has its second span measured and
        then dropped, so a retry would hide the very wait the phase exists to
        explain. The counter follows the same rule -- a turn that waited once
        is one waiting turn, however many passes that took. The "already
        opened" flag is the caller's local, not provider state: concurrent
        acquisitions in this process each measure their own wait.
        """
        measured.enter_context(phase_span(TurnPhase.SANDBOX_CAPACITY_WAIT))
        record_capacity_wait()
        logger.info("Waiting for a replica slot before creating sandbox %s", sandbox_id)
        return True

    def _mark_starting(self, sandbox_id: str) -> None:
        """Record that this process is creating *sandbox_id* and waiting on it.

        Between ``backend.create`` and ``_register_created_sandbox`` a container
        is running, untracked and not warm -- exactly the shape
        ``_reconcile_orphans`` adopts. That window is the whole readiness
        budget, and on the released Compose profile it is longer than the
        ownership recovery grace (one lease TTL), so neither the grace nor the
        maps can tell "still starting here" from "orphaned". Two marks cover
        the two halves: this set is the same-process half (the idle checker's
        reconciliation defers a starting id, and the renewal thread refreshes
        its lease), and the ``own:`` lease the create path publishes before it
        starts waiting is the cross-instance half (a peer's reconciliation sees
        an owner and defers). Set before the container exists so there is no
        instant at which the container is running and unmarked.

        Refuses an id a reaper in this process has reserved for teardown: the
        reservation's predicate and this mark are checked in the same critical
        section, so exactly one of "still starting here" and "reserved for
        teardown" holds at any instant. Creating under a name that is being
        stopped would either collide with the container mid-stop and adopt
        it, or start a generation the reaper's retry could not tell apart.

        The create paths reach this through ``_admit_create``, which makes the
        same mark inside the replica budget's own critical section; this is the
        mark without the budget, for a caller that already holds a slot.

        Raises:
            SandboxBeingDestroyedError: the id is reserved for teardown here.
        """
        with self._lock:
            if self._being_torn_down_locally(sandbox_id):
                raise SandboxBeingDestroyedError(sandbox_id)
            self._starting.add(sandbox_id)
            self._record_start_admission_locked(sandbox_id)

    def _record_start_admission_locked(self, sandbox_id):
        references = getattr(self, "_starting_admissions", None)
        if references is None:
            references = self._starting_admissions = {}
        references[sandbox_id] = OWNER_ADMISSION.get()

    def _unmark_starting(self, sandbox_id: str, *, native_reservation=None) -> None:
        """Drop the starting mark once the container is tracked or destroyed.

        Ordering matters on the failure path: the mark must outlive the
        ownership-fenced destroy, or reconciliation could adopt the container in
        the instant between the readiness timeout and the teardown reservation.

        The mark is also the replica reservation, so dropping one an
        acquisition abandoned -- a failed create, a readiness timeout, a
        cancellation -- is what returns its slot. A mark that became a tracked
        container hands the slot on rather than freeing it, and the waiter this
        wakes simply finds the count unchanged.
        """
        with self._lock:
            if native_reservation is not None:
                reservations = getattr(self, "_native_start_reservations", {})
                if reservations.get(sandbox_id) is not native_reservation:
                    return
                reservations.pop(sandbox_id)
            self._starting.discard(sandbox_id)
            getattr(self, "_starting_admissions", {}).pop(sandbox_id, None)
            self._wake_capacity_waiters_locked()

    def _reserve_local_teardown(self, sandbox_id: str, still_reapable: Callable[[], bool]) -> bool:
        """Reserve *sandbox_id* for teardown by this process.

        ``still_reapable`` is evaluated in the **same** critical section as the
        reservation, so no acquire can slip between the last check and the mark.
        That pairing is the whole point: checking first and marking second is the
        window, not a narrower version of it.

        Consequence, and the one rule a new caller has to know: **the predicate
        runs with ``self._lock`` held**, which is a plain ``Lock``, so a predicate
        that touches the lock — directly, or via a provider method that takes it —
        deadlocks. Predicates must be cheap, non-blocking reads of the maps
        (``sandbox_id in self._warm_pool``, a ``_last_activity`` comparison). The
        constraint is stated rather than engineered around on purpose: making the
        lock reentrant to tolerate it would trade a loud hang for a quiet class of
        re-entrancy bugs everywhere else in this provider.
        """
        with self._lock:
            if sandbox_id in self._local_teardown or not still_reapable():
                return False
            self._local_teardown.add(sandbox_id)
            return True

    def _finish_local_teardown(self, sandbox_id: str) -> None:
        with self._lock:
            self._local_teardown.discard(sandbox_id)

    def _being_torn_down_locally(self, sandbox_id: str) -> bool:
        """Whether a reaper thread in *this* process holds *sandbox_id*.

        Callers must already hold ``self._lock``.
        """
        return sandbox_id in self._local_teardown

    def _acquire_epoch_of(self, sandbox_id: str) -> int:
        """Snapshot the acquire generation, so a stale decision can be detected.

        Bumped only by ``_publish_ownership`` — i.e. exactly when an acquire path
        (re)takes the lease on the way to handing the sandbox to an agent.
        Re-establishing a lapsed lease from ``_refresh_ownership`` deliberately
        does not bump it: nothing was handed out, so a reaper's decision about
        that id is still current.
        """
        with self._lock:
            return self._acquire_epoch.get(sandbox_id, 0)

    def _claim_ownership(self, sandbox_id: str, *, for_destroy: bool = False) -> bool:
        """Take (or refresh) ownership of *sandbox_id*.

        A successful claim is what makes acting on the container safe: while we
        hold the lease a peer's claim fails. With ``for_destroy`` the lease is
        additionally marked as a teardown, which a concurrent acquire-side
        ``take()`` refuses — that is what closes the ownership-check → container-
        stop window the deleted per-sandbox flock guard used to cover.

        Fails closed on a backend error: ownership unknown is treated as
        "not ours" so we neither adopt nor destroy the container.
        """
        try:
            return self._ownership.claim(sandbox_id, for_destroy=for_destroy)
        except OwnershipBackendError as e:
            logger.warning("Sandbox ownership claim failed for %s (treating as not owned): %s", sandbox_id, e)
            return False

    def _release_ownership(self, sandbox_id: str) -> None:
        try:
            self._ownership.release(sandbox_id)
        except OwnershipBackendError as e:
            # Best effort: the lease expires on its own, so a failed release
            # delays reuse rather than corrupting ownership.
            logger.warning("Failed to release sandbox ownership for %s: %s", sandbox_id, e)

    def _refresh_ownership(self, sandbox_id: str) -> bool:
        """Keep holding *sandbox_id*'s lease. False when a peer has taken it.

        A **lapsed** lease is re-established rather than treated as lost: nobody
        holds it, so re-claiming is safe, and this is what keeps a Redis restart
        (which drops every key) from evicting every live sandbox fleet-wide. A
        lease a peer actually holds is never re-taken — that is the #4206 kill.
        """
        try:
            outcome = self._ownership.renew(sandbox_id)
        except OwnershipBackendError as e:
            # Unknown, not lost: keep the sandbox and retry next tick. The TTL
            # still bounds how long a genuinely dead owner holds the lease.
            logger.warning("Could not renew sandbox ownership for %s, will retry: %s", sandbox_id, e)
            return True

        if outcome is RenewOutcome.RENEWED:
            return True
        if outcome is RenewOutcome.LAPSED:
            # Free: re-establish. This is the deliberate fail-open renewal path,
            # so it cannot use `_claim_ownership`: that helper turns a backend
            # error into False for adopt/reap callers, which would conflate an
            # outage between these two round trips with a peer takeover and
            # evict a live sandbox. Unknown means keep-and-retry here, exactly as
            # it does when the `renew()` call itself cannot answer above.
            try:
                if self._ownership.claim(sandbox_id):
                    logger.info("Re-established a lapsed ownership lease for %s", sandbox_id)
                    return True
            except OwnershipBackendError as e:
                logger.warning("Could not re-establish lapsed lease for %s, will retry: %s", sandbox_id, e)
                return True
            logger.warning("Lapsed ownership lease for %s was taken by a peer", sandbox_id)
            return False
        return False

    @contextlib.contextmanager
    def _held_teardown_lease(self, sandbox_id: str):
        """Keep *sandbox_id*'s teardown marker alive for as long as its stop runs.

        ``claim(..., for_destroy=True)`` writes the ``del:`` marker with the
        ordinary lease TTL, and normal ``renew()`` extends only ``own:`` while
        deliberately reporting a teardown as ``LOST``. Active and unhealthy
        destroy paths drop the sandbox from the maps ``_renew_owned_leases``
        iterates; the warm path keeps its entry visible until the stop succeeds,
        so ``_forget_lost_sandbox`` separately honours ``_local_teardown`` rather
        than misreading our own marker as a peer takeover. Without this heartbeat,
        a container stop that outlived the TTL let the marker lapse, a peer's
        ``take()`` succeeded against the still-running container, and the stop
        landed on the turn that had just been handed it — the very window the
        ``del:`` state exists to close, reopened by its own expiry.

        This is what the per-sandbox ``flock`` used to cover for free: a held lock
        cannot expire. A lease can, so the exclusion has to be held deliberately
        rather than assumed to outlast the work it guards. Reachable without an
        abnormal backend — the config schema permits very short derived TTLs
        (Redis down to 1 ms), so a legal setting can put the TTL below a normal
        container stop, and ``LocalContainerBackend._stop_container`` passes no
        ``timeout`` to ``subprocess.run``, so a wedged daemon blocks unbounded even
        at the default 120s.

        The TTL stays finite on purpose: the heartbeat dies with the process, so a
        destroyer that crashes mid-stop still releases the container one TTL later
        instead of marking it undestroyable forever.

        The final release is the heartbeat's own last act, not the caller's. A
        refresh ``claim`` still in flight when the context exits (the socket
        timeout bounds it, but it can be mid-call) would otherwise land *after* a
        caller-side release and rewrite the ``del:`` marker on a container whose
        stop had already completed — stranding a fresh ``take()`` (or rolling back
        a fresh create) until the TTL. Releasing from inside the heartbeat, after
        its loop has stopped, sequences the release strictly after the last
        refresh, so no claim can follow it.
        """
        stop = threading.Event()
        native_proof, native_context = begin_native_lease(self, sandbox_id)

        def beat() -> None:
            interval = self._ownership_config.renewal_interval_seconds
            try:
                while not stop.wait(interval):
                    try:
                        if not self._ownership.claim(sandbox_id, for_destroy=True):
                            native_proof.lost.set()
                            # Only reachable if the store lost our marker *and* a
                            # peer took it (e.g. a flush mid-stop). The stop is
                            # already in flight and cannot be recalled, so say so
                            # loudly rather than let a peer's container die without
                            # a trace.
                            logger.error(
                                "Lost the teardown exclusion for %s while its container stop was still in flight; a peer may have taken it",
                                sandbox_id,
                            )
                            return
                    except Exception as e:
                        native_proof.lost.set()
                        # Broad on purpose: a refresh that raises must not kill the
                        # heartbeat and strand the marker for a stop that can run
                        # unbounded. Unknown, not lost — the marker may still be
                        # live and the TTL bounds a stale one. Retry on the next tick.
                        logger.warning("Could not refresh the teardown lease for %s, will retry: %s", sandbox_id, e)
            finally:
                # Release last, from the heartbeat itself, so an in-flight refresh
                # can never run after the marker is cleared. `release()` drops only
                # our own lease, so this is a safe no-op if a peer took it above.
                self._release_ownership(sandbox_id)

        beater = threading.Thread(target=beat, name="sandbox-teardown-lease", daemon=True)
        try:
            beater.start()
            yield native_proof
        finally:
            end_native_lease(native_proof, native_context)
            stop.set()
            if beater.ident is not None:
                beater.join(timeout=self._TEARDOWN_JOIN_TIMEOUT_SECONDS)
            if beater.is_alive():
                # The budget covers a normally timing-out refresh plus the final
                # release. The release is the heartbeat's job and is still
                # pending; clearing the marker here would reopen the exact race
                # this owns, so leave it — the thread will release when it
                # unblocks, or the TTL will reap it.
                logger.warning(
                    "Teardown heartbeat for %s did not exit within %.1fs; its lease release is deferred to that thread",
                    sandbox_id,
                    self._TEARDOWN_JOIN_TIMEOUT_SECONDS,
                )

    # ── Startup reconciliation ────────────────────────────────────────────

    def _adoptable_after_grace(self, sandbox_id: str, now: float) -> bool:
        """Whether *sandbox_id* has looked unowned long enough to be a real orphan.

        An absent lease normally proves the owner died and its TTL ran out. But
        the store can lose every key while every owner is alive and serving — a
        Redis restart without persistence, or eviction under ``maxmemory``
        pressure. ``_refresh_ownership`` already refuses to read that as
        abandonment (``LAPSED`` is re-established, not surrendered). Reading the
        same signal as "orphan, adopt" here would contradict it on the other
        path: whoever reconciles first would adopt every live container in the
        window before its owner's next renewal tick, that owner's renewal would
        then report ``LOST``, and it would drop a sandbox it is actively serving
        for the adopter to idle-destroy — #4206 through the back door.

        Waiting one full lease TTL rebuilds the delay the state loss erased. A
        live owner republishes within one renewal interval, which is shorter than
        the TTL by construction (``ttl_multiplier >= 2``), so only a container
        whose owner is really gone stays unowned across the whole grace.
        """
        if not self._ownership.supports_cross_process:
            # No peer can hold a lease this store would show us, so an unowned
            # container cannot be a live peer's — it is from a dead lifecycle of
            # this process. Single-instance deployments keep instant cleanup, and
            # a grace could not help a multi-worker one on this store anyway:
            # peers are invisible to each other's leases with or without it.
            return True

        try:
            current_owner = self._ownership.owner(sandbox_id)
        except OwnershipBackendError as e:
            # Unknown, not free: fail closed, same as _claim_ownership.
            logger.warning("Could not read sandbox ownership for %s during reconciliation (deferring adoption): %s", sandbox_id, e)
            return False

        if current_owner is not None:
            # Owned — by a peer, or already by us. Either way not an orphan, and
            # a live owner republishing must restart the grace rather than let a
            # stale one expire over its lease.
            self._unowned_since.pop(sandbox_id, None)
            return False

        first_seen = self._unowned_since.setdefault(sandbox_id, now)
        return now - first_seen >= compute_lease_ttl(self._ownership_config)

    @native_cleanup(refused=False)
    def _replace_incompatible_sandbox(self, info: SandboxInfo, now: float) -> bool:
        try:
            with self._candidate_owner_scope(info):
                return self._replace_incompatible_sandbox_in_owner(info, now)
        except (StorageHostUnqualified, SandboxRuntimeAdmissionError):
            return False

    def _replace_incompatible_sandbox_in_owner(self, info: SandboxInfo, now: float) -> bool:
        """Destroy an incompatible sandbox only after both ownership fences.

        Backends report policy mismatches through ``SandboxInfo`` without
        mutating Docker state. That is essential during rolling upgrades: an
        older Gateway may still be serving the container under a live lease.
        Replacement is therefore an orphan-reconciliation operation, not a
        discovery side effect. The recovery grace protects against ownership
        store state loss, the teardown lease excludes peers, and the local
        reservation excludes this provider's own acquire/reaper paths.
        """
        if self._managed_pool_required() and not self._pool_runtime_current():
            return False
        try:
            self._assert_managed_container(info)
        except (StorageHostUnqualified, SandboxRuntimeAdmissionError):
            return False
        if not info.requires_replacement:
            return False
        if not self._adoptable_after_grace(info.sandbox_id, now):
            return False
        record_teardown_attempt()
        if not self._reserve_local_teardown(
            info.sandbox_id,
            lambda: info.sandbox_id not in self._sandboxes and info.sandbox_id not in self._sandbox_infos and info.sandbox_id not in self._warm_pool and info.sandbox_id not in self._starting,
        ):
            record_teardown_refusal()
            return False

        try:
            if not self._claim_ownership(info.sandbox_id, for_destroy=True):
                record_teardown_refusal()
                return False
            with self._held_teardown_lease(info.sandbox_id):
                outcome, _error = self._backend_destroy(info)
            if outcome is not DestroyOutcome.ABSENT:
                # Reconciliation only re-enumerates sandbox containers; a
                # sidecar or network left behind would never be seen again, so
                # the set is tracked here for retry like every other consumer.
                logger.warning("Failed to replace sandbox %s with incompatible provisioning policy: %s", info.sandbox_id, outcome)
                self._quarantine_after_failed_destroy(info.sandbox_id, info, outcome, identity=None)
                return False
            record_resource_teardown()
            self._unowned_since.pop(info.sandbox_id, None)
            logger.info("Removed orphaned sandbox %s with incompatible provisioning policy", info.sandbox_id)
            return True
        finally:
            self._finish_local_teardown(info.sandbox_id)

    def _reconcile_orphans(self) -> None:
        """Reconcile orphaned containers left by previous process lifecycles.

        On startup (and periodically from the idle checker), enumerate running
        containers matching our prefix and adopt **true orphans** into the warm
        pool.  A container is only adopted when this instance can claim its
        ownership lease — so multi-instance gateways cannot adopt and later
        idle-destroy a peer's live sandbox (#4206).

        Adopted orphans get a fresh warm-pool timestamp; the idle checker then
        destroys them if nobody re-acquires within ``idle_timeout``.  That still
        cleans containers left by a crashed process once its lease expires.

        An unowned container is not adopted on sight — it must stay unowned for a
        recovery grace first, so a store that lost its state cannot be mistaken
        for a fleet of dead owners (see ``_adoptable_after_grace``).
        """
        if self._managed_pool_required() and not self._pool_runtime_current():
            return
        recover_teardowns(self)
        try:
            running = self._backend.list_running()
        except Exception as e:
            logger.warning(f"Failed to enumerate running containers during startup reconciliation: {e}")
            return

        # Forget grace timers for containers that no longer exist, so a
        # long-lived instance does not accumulate an entry per destroyed
        # container. Runs before the empty-list return so it also drains.
        running_ids = {info.sandbox_id for info in running}
        self._unowned_since = {sid: seen for sid, seen in self._unowned_since.items() if sid in running_ids}

        if not running:
            return

        current_time = time.time()
        adopted = 0
        replaced = 0
        skipped_live = 0
        deferred = 0

        for info in running:
            try:
                with self._candidate_owner_scope(info):
                    store = self._quarantine_store()
                    if store.contains(info):
                        if isinstance(self._backend, RemoteSandboxBackend) and not store.contains_generation(info):
                            deferred += 1
                            continue
                        info.requires_replacement = True
                    elif isinstance(self._backend, RemoteSandboxBackend):
                        if not info.container_id or not (info.runtime_running is True or info.runtime_ended):
                            deferred += 1
                            continue
                        if info.runtime_ended:
                            info.requires_replacement = True
                    age = current_time - info.created_at if info.created_at > 0 else float("inf")
                    with self._lock:
                        starting = info.sandbox_id in self._starting
                    if starting:
                        # This process started it and is waiting for it to become
                        # ready: not an orphan, not replaceable, not adoptable. The
                        # grace below cannot say so on its own (the memory store has
                        # none, and the released profile's budget is one TTL).
                        deferred += 1
                        logger.debug("Deferring container %s during reconciliation: this instance is still waiting for it to become ready", info.sandbox_id)
                        continue
                    try:
                        self._assert_managed_container(info)
                    except (StorageHostUnqualified, SandboxRuntimeAdmissionError):
                        deferred += 1
                        continue
                    if info.requires_replacement:
                        if self._replace_incompatible_sandbox(info, current_time):
                            replaced += 1
                        else:
                            deferred += 1
                            logger.debug(
                                "Deferring replacement of container %s during reconciliation: owned, locally tracked, or not yet past the recovery grace",
                                info.sandbox_id,
                            )
                        continue

                    if not self._adoptable_after_grace(info.sandbox_id, current_time):
                        deferred += 1
                        logger.debug("Deferring container %s during reconciliation: owned, or not yet past the recovery grace", info.sandbox_id)
                        continue
                    # A closed Gateway accounts for this primary separately. Claiming it
                    # before ordinary publication is allowed leaves an untracked lease
                    # that can keep that accounting from finishing on every retry.
                    with self._lock:
                        self._assert_managed_publication(info)
                    # Claim second: a successful claim proves the container is not a
                    # peer's and locks peers out. It says nothing about *us* — it
                    # succeeds against our own lease by design — so it is not a substitute
                    # for the local teardown check below. The grace above is likewise a
                    # precondition, not a substitute; only the claim is atomic.
                    if not self._claim_ownership(info.sandbox_id):
                        skipped_live += 1
                        logger.debug("Skipping container %s during reconciliation: owned by another instance", info.sandbox_id)
                        continue

                    self._assert_managed_container(info)

                    # Single lock acquisition per container: atomic check-and-insert.
                    # Avoids a TOCTOU window between the "already tracked?" check and the
                    # warm-pool insert.
                    with self._lock:
                        if self._managed_runtime_required and not self._pool_runtime_current():
                            continue
                        try:
                            self._assert_managed_publication(info)
                        except (StorageHostUnqualified, SandboxRuntimeAdmissionError):
                            deferred += 1
                            continue
                        if info.sandbox_id in self._sandboxes or info.sandbox_id in self._warm_pool or info.sandbox_id in self._starting:
                            # `_starting` re-checked here, not only at the loop head:
                            # a create can mark the id between the two, and parking a
                            # container mid-readiness hands eviction a live start.
                            continue
                        if self._being_torn_down_locally(info.sandbox_id):
                            # Adoption is a promote, so it needs the same reservation
                            # check as the other three. A container being torn down here
                            # is untracked and still running, which is exactly the shape
                            # this loop adopts — and neither the claim nor the grace
                            # excludes it. On `memory` the grace is skipped outright
                            # (`supports_cross_process = False`), so nothing else stands
                            # in the way there at all; adopting would park a container
                            # into the warm pool moments before its stop lands, leaving a
                            # dead entry for the next reclaim to hand out.
                            deferred += 1
                            logger.debug("Deferring container %s during reconciliation: this instance is tearing it down", info.sandbox_id)
                            continue
                        self._warm_pool[info.sandbox_id] = (info, time.monotonic())
                        # Whose it is, as the backend recorded it on the container at
                        # creation, so a refused owner's adopted sandbox can be ended;
                        # ``None`` (an older container) stays unattributed.
                        self._warm_pool_identity[info.sandbox_id] = info.owner
                    self._unowned_since.pop(info.sandbox_id, None)
                    adopted += 1
                    logger.info(f"Adopted container {info.sandbox_id} into warm pool (age: {age:.0f}s)")

            except (StorageHostUnqualified, SandboxRuntimeAdmissionError):
                deferred += 1
                continue

        logger.info(
            "Startup reconciliation complete: %s adopted into warm pool, %s incompatible orphan(s) replaced, %s skipped (live peer ownership), %s deferred (owned, locally tracked, or within recovery grace), %s total found",
            adopted,
            replaced,
            skipped_live,
            deferred,
            len(running),
        )

    # ── Deterministic ID ─────────────────────────────────────────────────

    @staticmethod
    def _effective_acquire_user_id(user_id: str | None) -> str:
        return user_id or get_effective_user_id()

    @staticmethod
    def _thread_key(thread_id: str, user_id: str) -> tuple[str, str]:
        return (user_id, thread_id)

    @staticmethod
    def _deterministic_sandbox_id(thread_id: str, user_id: str) -> str:
        """Generate a deterministic sandbox ID from user/thread scope.

        Includes user_id so a previously-created default-bucket sandbox cannot be
        reused for an auth/channel run that should mount a user-scoped bucket.

        During a mixed-version rollout, older 8-character containers are not
        reused under the new 16-character identity. They remain eligible for
        normal orphan cleanup while the first new-version acquire cold-starts.
        """
        return derive_sandbox_scope_token(user_id=user_id, thread_id=thread_id)

    @staticmethod
    def _thread_skill_projection_active(thread_id: str, user_id: str) -> bool:
        active = get_paths().thread_skills_view_dir(thread_id, user_id=user_id).exists()
        if isinstance(thread_id, SkillSandboxScope) and not active:
            raise SandboxRuntimeError("The isolated sandbox skill projection is missing")
        return active

    @staticmethod
    def _policy_scoped_sandbox_id(
        thread_id: str,
        user_id: str,
        skills_container_path: str,
    ) -> str:
        """Return a root-aware domain-separated identity for a policy sandbox."""
        normalized_root = _normalize_skills_container_path(skills_container_path)
        seed = b"agent-skills-v2\0" + user_id.encode() + b"\0" + thread_id.encode() + b"\0" + normalized_root.encode()
        return hashlib.sha256(seed).hexdigest()[:16]

    @staticmethod
    def _custom_root_sandbox_id(
        thread_id: str,
        user_id: str,
        skills_container_path: str,
    ) -> str:
        """Return an identity for a shared-view sandbox at a custom root."""
        normalized_root = _normalize_skills_container_path(skills_container_path)
        seed = b"skills-root-v1\0" + user_id.encode() + b"\0" + thread_id.encode() + b"\0" + normalized_root.encode()
        return hashlib.sha256(seed).hexdigest()[:16]

    def _assert_active_identity_available_locked(
        self,
        sandbox_id: str,
        requested_key: tuple[str, str],
    ) -> None:
        """Fail closed if an active truncated ID belongs to another identity."""
        if sandbox_id not in self._sandboxes and sandbox_id not in self._sandbox_infos:
            return

        stored_key = self._active_sandbox_identity.get(sandbox_id)
        if stored_key is None:
            matching_keys = [key for key, mapped_id in self._thread_sandboxes.items() if mapped_id == sandbox_id]
            if len(matching_keys) == 1:
                stored_key = matching_keys[0]
        if stored_key != requested_key:
            raise SandboxIdentityCollisionError(sandbox_id, stored_key, requested_key)

    def _assert_warm_identity_available_locked(
        self,
        sandbox_id: str,
        requested_key: tuple[str, str],
    ) -> None:
        """Fail closed if a warm ID changed tenants during an acquire."""
        if sandbox_id not in self._warm_pool:
            return
        # A startup-adopted entry from a container with no owner label has
        # unknown identity until its first reclaim.
        stored_key = self._warm_pool_identity.get(sandbox_id)
        if stored_key is not None and stored_key != requested_key:
            raise SandboxIdentityCollisionError(sandbox_id, stored_key, requested_key)

    # ── Mount helpers ────────────────────────────────────────────────────

    def _get_extra_mounts(self, thread_id: str | None, *, user_id: str | None = None) -> list[tuple[str, str, bool]]:
        """Collect all extra mounts for a sandbox (thread-specific + skills)."""
        mounts: list[tuple[str, str, bool]] = []
        skills_container_path = self._configured_skills_container_path()

        if thread_id:
            mounts.extend(self._get_thread_mounts(thread_id, user_id=user_id))
            logger.info(f"Adding thread mounts for thread {thread_id}: {mounts}")

        skills_mounts = self._get_skills_mounts(
            thread_id,
            user_id=user_id,
            skills_container_path=skills_container_path,
        )
        if skills_mounts:
            mounts.extend(skills_mounts)
            logger.info(f"Adding skills mounts: {skills_mounts}")

        effective_user_id = self._effective_acquire_user_id(user_id)
        thread_projection_active = bool(
            thread_id
            and self._thread_skill_projection_active(
                thread_id,
                effective_user_id,
            )
        )
        user_skill_mounts = (
            []
            if thread_projection_active
            else self._get_user_skill_mounts(
                user_id=user_id,
                skills_container_path=skills_container_path,
            )
        )
        if user_skill_mounts:
            mounts.extend(user_skill_mounts)
            logger.info(f"Adding user skill mounts: {user_skill_mounts}")

        lark_cli_mounts = self._get_lark_cli_runtime_mounts(user_id=user_id)
        if lark_cli_mounts:
            mounts.extend(lark_cli_mounts)
            logger.info(f"Adding Lark CLI runtime mounts: {lark_cli_mounts}")

        return self._dedupe_mounts_by_container_path(mounts)

    def _local_config_mount_exclusion_root(
        self,
        thread_id: str | None,
        *,
        user_id: str,
    ) -> str | None:
        """Return the skills subtree owned by a policy-scoped local sandbox."""
        if not isinstance(self._backend, LocalContainerBackend) or not thread_id:
            return None
        if not self._thread_skill_projection_active(thread_id, user_id):
            return None
        return self._configured_skills_container_path()

    def _configured_skills_container_path(self) -> str:
        """Return the provider-startup skills root used by IDs and mounts."""
        # A few mount-helper callers intentionally construct an uninitialized
        # provider. Production instances always use the startup snapshot, while
        # that narrow compatibility path loads the same validated value lazily.
        config = getattr(self, "_config", None)
        if not isinstance(config, dict):
            config = self._load_config()
        return _normalize_skills_container_path(
            config.get(
                "skills_container_path",
                DEFAULT_SKILLS_CONTAINER_PATH,
            )
        )

    @staticmethod
    def _dedupe_mounts_by_container_path(mounts: list[tuple[str, str, bool]]) -> list[tuple[str, str, bool]]:
        """Keep the first mount for each container path.

        Duplicate container paths are rejected by the provisioner and can also
        fail local Docker creation. The earlier mount wins because mount helpers
        are appended in priority order: thread data, skill roots, integration
        skill roots, then integration runtimes/credentials.
        """
        seen: set[str] = set()
        deduped: list[tuple[str, str, bool]] = []
        for host_path, container_path, read_only in mounts:
            if container_path in seen:
                logger.warning(
                    "Skipping duplicate sandbox mount for container path %s from host %s",
                    container_path,
                    host_path,
                )
                continue
            seen.add(container_path)
            deduped.append((host_path, container_path, read_only))
        return deduped

    @staticmethod
    def _get_thread_mounts(thread_id: str, *, user_id: str | None = None) -> list[tuple[str, str, bool]]:
        """Get volume mounts for a thread's data directories.

        Creates directories if they don't exist (lazy initialization).
        Mount sources use host_base_dir so that when running inside Docker with a
        mounted Docker socket (DooD), the host Docker daemon can resolve the paths.
        """
        from deerflow_extension_api.storage import StorageUnsupported

        from deerflow.config import get_app_config
        from deerflow.config.app_config import peek_loaded_app_config
        from deerflow.config.paths import peek_scoped_paths

        try:
            resource_config = get_app_config()
        except FileNotFoundError:
            resource_config = peek_loaded_app_config()
        paths = peek_scoped_paths()
        effective_user_id = AioSandboxProvider._effective_acquire_user_id(user_id)
        from deerflow.spaces.chat_paths import ChatStoragePaths

        if isinstance(paths, ChatStoragePaths):
            if paths.has_personal_files:
                paths.ensure_thread_dirs(thread_id, user_id=effective_user_id)
            mounts = paths.mounts(thread_id, user_id=effective_user_id)
            mounts.validate_sources()
            return list(mounts.binds)
        if getattr(getattr(resource_config, "storage_spaces", None), "enabled", False) is True:
            raise StorageUnsupported("AIO thread mounts require fresh owning-loop storage admission and filesystem writer fencing")
        paths = get_paths()
        paths.ensure_thread_dirs(thread_id, user_id=effective_user_id)

        mounts = [
            (paths.host_sandbox_work_dir(thread_id, user_id=effective_user_id), f"{VIRTUAL_PATH_PREFIX}/workspace", False),
            (paths.host_sandbox_uploads_dir(thread_id, user_id=effective_user_id), f"{VIRTUAL_PATH_PREFIX}/uploads", False),
            (paths.host_sandbox_outputs_dir(thread_id, user_id=effective_user_id), f"{VIRTUAL_PATH_PREFIX}/outputs", False),
        ]
        if effective_user_id is not None:
            # The person's own files: one directory per user, the same in every
            # sandbox of theirs, so a file kept in one chat is on the next one's
            # disk. Only a caller that passes no user at all (the legacy thread
            # layout) has no user bucket to mount.
            paths.ensure_user_files_dir(effective_user_id)
            mounts.append((paths.host_user_files_dir(effective_user_id), f"{VIRTUAL_PATH_PREFIX}/files", False))
        # The company's Shared area, the same for everyone and read-only in
        # the sandbox: publication is the Gateway's alone.
        paths.ensure_shared_dir()
        mounts.append((paths.host_shared_dir(), f"{VIRTUAL_PATH_PREFIX}/shared", True))
        return mounts + [
            # ACP workspace: read-only inside the sandbox (lead agent reads results;
            # the ACP subprocess writes from the host side, not from within the container).
            (paths.host_acp_workspace_dir(thread_id, user_id=effective_user_id), "/mnt/acp-workspace", True),
        ]

    @staticmethod
    def _get_skills_mounts(
        thread_id: str | None = None,
        *,
        user_id: str | None = None,
        skills_container_path: str | None = None,
    ) -> list[tuple[str, str, bool]]:
        """Get skills directory mount configurations for three-way skills layout.

        Mirrors ``LocalSandboxProvider._build_thread_path_mappings`` for AIO
        sandboxes: public, per-user custom, and legacy (pre-migration
        global-custom) skills are mounted to separate container subdirectories so
        that ``Skill.get_container_path()`` category-aware paths resolve
        correctly inside the sandbox.

        Mount sources use ``DEER_FLOW_HOST_BASE_DIR`` when running inside
        Docker (DooD) so the host Docker daemon can resolve the projection
        paths.
        """
        mounts: list[tuple[str, str, bool]] = []
        try:
            config = get_app_config()
            container_path = _normalize_skills_container_path(skills_container_path or config.skills.container_path)
            effective_user_id = AioSandboxProvider._effective_acquire_user_id(user_id)
            paths = get_paths()
            host_base_dir = str(paths.host_base_dir)

            if thread_id and AioSandboxProvider._thread_skill_projection_active(
                thread_id,
                effective_user_id,
            ):
                host_root = paths.host_thread_skills_view_dir(
                    thread_id,
                    user_id=effective_user_id,
                )
                return [
                    (
                        join_host_path(host_root, category.value),
                        f"{container_path}/{category.value}",
                        True,
                    )
                    for category in SkillCategory
                ]

            AioSandboxProvider._ensure_skills_projection(effective_user_id)

            # 1. Public skills: global, read-only — static, shared by all threads
            mounts.append(
                (
                    join_host_path(host_base_dir, "skills_view", "public"),
                    f"{container_path}/public",
                    True,
                )
            )

            # 2. Per-user custom skills: read-only, per-thread/per-user
            host_user_custom = join_host_path(
                host_base_dir,
                "users",
                effective_user_id,
                "skills_view",
                "custom",
            )
            mounts.append(
                (
                    host_user_custom,
                    f"{container_path}/custom",
                    True,
                )
            )

            # 3. Legacy visibility is encoded by projection contents. Keep the
            # mount stable even when the directory is empty so a later state
            # change is visible without recreating the sandbox.
            mounts.append(
                (
                    join_host_path(host_base_dir, "users", effective_user_id, "skills_view", "legacy"),
                    f"{container_path}/legacy",
                    True,
                )
            )
        except Exception as e:
            if isinstance(thread_id, SkillSandboxScope):
                raise
            logger.warning("Could not setup skills mounts: %s", e)

        return mounts

    @staticmethod
    def _ensure_skills_projection(user_id: str):
        """Best-effort: a projection failure must not fail sandbox acquire.

        Called directly (for its side effect) from ``_acquire_internal`` /
        ``_acquire_internal_async`` outside any try/except, as well as from
        within ``_get_skills_mounts``'s own guarded block — swallowing here
        keeps both call sites safe without duplicating the guard.
        """
        from deerflow.skills.projection import ensure_skill_projections
        from deerflow.skills.storage import get_or_new_user_skill_storage

        try:
            storage = get_or_new_user_skill_storage(user_id, app_config=get_app_config())
            return ensure_skill_projections(storage)
        except Exception as exc:
            logger.warning("Could not ensure skills projection for user %s: %s", user_id, exc, exc_info=True)
            return None

    @staticmethod
    def _get_user_skill_mounts(
        *,
        user_id: str | None = None,
        skills_container_path: str | None = None,
    ) -> list[tuple[str, str, bool]]:
        """Mount enabled managed integration skills into AIO sandboxes.

        Per-user custom skills are already mounted by ``_get_skills_mounts``.
        Integration packages are shared, but their enabled state is per-user, so
        this helper mounts the user's projection instead of the raw shared root.
        """
        try:
            config = get_app_config()
            paths = get_paths()
            resolved_skills_container_path = _normalize_skills_container_path(skills_container_path or config.skills.container_path)
            effective_user_id = AioSandboxProvider._effective_acquire_user_id(user_id)
            AioSandboxProvider._ensure_skills_projection(effective_user_id)
            return [
                (
                    join_host_path(
                        str(paths.host_base_dir),
                        "users",
                        effective_user_id,
                        "skills_view",
                        "integrations",
                    ),
                    f"{resolved_skills_container_path}/integrations",
                    True,
                ),
            ]
        except Exception as e:
            logger.warning(f"Could not setup user skill mounts: {e}")
            return []

    @staticmethod
    def _lark_integration_active(user_id: str | None = None) -> bool:
        """Whether the managed Lark skill pack is installed for this user.

        Drives whether a sandbox requests the lark-cli runtime (init container /
        Gateway-download mount). Independent of whether a local ``sandbox-cli``
        dir exists, so remote/K8s can opt in without a Gateway-side download.
        """
        try:
            effective_user_id = AioSandboxProvider._effective_acquire_user_id(user_id)
            return lark_skills_installed(effective_user_id)
        except Exception as e:  # pragma: no cover - defensive
            logger.warning(f"Could not determine Lark integration state: {e}")
            return False

    @staticmethod
    def _lark_broker_active(user_id: str | None = None, *, observed_mode: bool | None = None) -> bool:
        """Whether this user's sandbox should use the lark-cli broker (Pattern B).

        True only when the Lark pack is installed AND the remote provisioner
        reports a configured broker image. When true, the provisioner keeps the
        credentials in a sidecar and the sandbox gets only a shim, so the
        Gateway-side credential-mount overlay must not run either.
        """
        if not AioSandboxProvider._lark_integration_active(user_id):
            return False
        from deerflow.integrations.lark_cli import sandbox_lark_broker_active

        return sandbox_lark_broker_active(observed_mode=observed_mode) if observed_mode is not None else sandbox_lark_broker_active()

    def _quarantine_store(self) -> SandboxQuarantine:
        store = getattr(self, "_quarantine", None)
        if store is None:
            scope = (self._config.get("provisioner_url") or "").rstrip("/") or f"local:{self._config.get('container_prefix', DEFAULT_CONTAINER_PREFIX)}"
            store = SandboxQuarantine(get_paths().base_dir / "sandbox-quarantine", scope)
            self._quarantine = store
        return store

    def _check_sandbox_reuse_policy(self, info: SandboxInfo, user_id: str) -> None:
        store = self._quarantine_store()
        if store.contains(info):
            if isinstance(self._backend, RemoteSandboxBackend) and not store.contains_generation(info):
                raise SandboxPolicyReplacementDeferredError(info.sandbox_id, reason="has an unverified quarantine generation")
            info.requires_replacement = True
        if info.requires_replacement:
            return
        if isinstance(self._backend, RemoteSandboxBackend) and self._lark_integration_active(user_id):
            # Unknown is not evidence of drift. An older provisioner cannot
            # create an attested replacement either, so refuse admission without
            # destroying the user's existing runtime or probing deployment mode.
            if info.lark_cli_broker is None:
                raise SandboxBrokerModeUnverifiedError(info.sandbox_id)
            # A contradictory Pod observation bypasses the cache, sharing one
            # refresh with other workers before deciding on replacement.
            try:
                required_broker = self._lark_broker_active(user_id, observed_mode=info.lark_cli_broker)
            except LarkBrokerCapabilityUnknownError:
                # The Pod's own attestation decides how it executes lark-cli, and
                # execution uses that attested mode. An unavailable deployment-level
                # probe only delays drift detection (replacement); it must not deny
                # reuse of a healthy runtime whose mode is attested. The drift
                # check re-runs on every later acquire once the probe recovers.
                logger.warning(
                    "Lark broker capability probe unavailable; reusing sandbox %s with its attested mode %s",
                    info.sandbox_id,
                    info.lark_cli_broker,
                )
                return
            if info.lark_cli_broker is not required_broker:
                info.requires_replacement = True

    @staticmethod
    def _get_lark_cli_runtime_mounts(*, user_id: str | None = None) -> list[tuple[str, str, bool]]:
        """Mount the per-user lark-cli config/data dirs used by Settings auth.

        Settings endpoints run ``lark-cli`` on the Gateway with
        ``LARKSUITE_CLI_CONFIG_DIR`` / ``DATA_DIR`` pointing at
        ``users/{user}/integrations/lark-cli``. Agent conversations run
        ``lark-cli`` inside the sandbox, so those same directories must be
        mounted into the container or the CLI sees a separate unauthenticated
        profile.

        The ``config`` dir holds the long-lived Lark ``appSecret`` (written by
        ``lark-cli config init`` on the Gateway, never in-sandbox), so it is
        mounted **read-only**: sandbox processes only need to read it, and a
        read-only bind stops a compromised agent from tampering with or
        replacing the app credentials. Newer ``lark-cli`` versions coordinate
        API calls through ``config/locks``, so that empty subdirectory is
        over-mounted writable without exposing the rest of ``config`` to
        writes. The ``data`` dir holds refreshable OAuth tokens that
        ``lark-cli auth`` updates in-sandbox, so it stays writable.
        This is defense-in-depth only — both dirs remain readable to arbitrary
        sandbox processes until the auth-proxy follow-up (issue #4338) lands.
        See the sandbox trust-boundary note in ``backend/AGENTS.md``.
        """
        try:
            paths = get_paths()
            effective_user_id = AioSandboxProvider._effective_acquire_user_id(user_id)
            ensure_lark_cli_credential_tree(effective_user_id, paths=paths)
            config_dir = paths.host_user_integration_config_dir(effective_user_id, LARK_CLI_INTEGRATION_ID)
            mounts = [
                (config_dir, LARK_CLI_SANDBOX_CONFIG_DIR, True),
                (join_host_path(config_dir, "locks"), LARK_CLI_SANDBOX_LOCKS_DIR, False),
                (paths.host_user_integration_data_dir(effective_user_id, LARK_CLI_INTEGRATION_ID), LARK_CLI_SANDBOX_DATA_DIR, False),
            ]
            runtime_dir = paths.base_dir / "integrations" / LARK_CLI_INTEGRATION_ID / "sandbox-cli"
            if runtime_dir.is_dir():
                mounts.append(
                    (
                        join_host_path(str(paths.host_base_dir), "integrations", LARK_CLI_INTEGRATION_ID, "sandbox-cli"),
                        LARK_CLI_SANDBOX_RUNTIME_DIR,
                        True,
                    )
                )
            return mounts
        except Exception as e:
            logger.warning(f"Could not setup Lark CLI runtime mounts: {e}")
            return []

    # ── Idle timeout management ──────────────────────────────────────────

    def _cleanup_idle_resources(self, idle_timeout: float) -> None:
        """Clean AIO resources idle longer than ``idle_timeout`` seconds."""
        with removal_wait(self._shutdown_begun), removal_rule(Background(self._shutdown_begun)):
            # Pick up containers whose peer leases expired since startup (crash path).
            self._reconcile_orphans()
            self._cleanup_idle_sandboxes(idle_timeout)

    def _shutdown_begun(self) -> bool:
        """Ends every wait for a place or for Docker's own removal, also once a failed shutdown has cleared its own flag for a retry."""
        return getattr(self, "_admission_closed", False) or self._shutdown_called

    # ── Ownership lease renewal ──────────────────────────────────────────

    def _start_lease_renewal(self) -> None:
        """Start the daemon thread that keeps this instance's leases alive.

        Deliberately not folded into the idle checker: that thread only starts
        when ``idle_timeout > 0``, so renewal riding on it silently stopped for
        ``idle_timeout: 0`` deployments — a supported config ("keep warm VMs
        until shutdown") — letting every lease lapse and reopening #4206 one TTL
        later. Liveness and reaping must not share a switch.
        """
        if self._renewal_thread is not None and self._renewal_thread.is_alive():
            return

        self._renewal_stop.clear()
        self._renewal_thread = threading.Thread(
            target=self._lease_renewal_loop,
            name="sandbox-lease-renewal",
            daemon=True,
        )
        self._renewal_thread.start()
        logger.info(
            "Started sandbox ownership renewal thread (interval: %.1fs, ttl: %.1fs)",
            self._ownership_config.renewal_interval_seconds,
            self._ownership_config.renewal_interval_seconds * self._ownership_config.ttl_multiplier,
        )

    def _stop_lease_renewal(self) -> None:
        self._renewal_stop.set()
        thread = self._renewal_thread
        if thread is None or thread is threading.current_thread():
            return
        if thread.is_alive():
            thread.join(timeout=5)
        if thread.is_alive():
            raise RuntimeError("Sandbox lease-renewal thread is still running after stop timeout")

    def _lease_renewal_loop(self) -> None:
        interval = self._ownership_config.renewal_interval_seconds
        while not self._renewal_stop.wait(interval):
            try:
                self._renew_owned_leases()
            except Exception:
                logger.exception("Error in sandbox ownership renewal loop")

    def _renew_owned_leases(self) -> None:
        """Renew every container this instance believes it owns.

        Covers warm entries as well as active ones: a warm container is still
        ours (we hold it for fast reclaim), so letting its lease lapse would let
        a peer adopt a container we are about to hand back to its thread.

        Only a lease a **peer** now holds means the container is no longer ours;
        a lapsed one is re-established (see ``_refresh_ownership``). Conflating
        the two would evict every live sandbox on this instance the first time
        the store lost its state.

        Covers containers still in their readiness wait as well: the create
        path takes their lease before it starts waiting, and a wait longer than
        the lease TTL (the released profile's budget is one TTL) would otherwise
        let that lease lapse mid-start and hand a peer's reconciliation an
        apparent orphan.
        """
        with self._lock:
            owned_ids = list(self._sandboxes.keys()) + list(self._warm_pool.keys()) + list(self._starting)

        for sandbox_id in owned_ids:
            # Snapshot before the round trip: by the time `renew()` answers LOST,
            # an acquire in this process may already have taken the lease back
            # and promoted the id, and the answer is about the lease we held then.
            epoch = self._acquire_epoch_of(sandbox_id)
            if not self._refresh_ownership(sandbox_id):
                logger.warning("Lost sandbox ownership lease for %s; dropping it from this instance", sandbox_id)
                self._forget_lost_sandbox(sandbox_id, expected_epoch=epoch)
                continue

    def _forget_lost_sandbox(self, sandbox_id: str, *, expected_epoch: int | None = None, gone_info: SandboxInfo | None = None) -> None:
        """Drop a sandbox after losing its lease or observing its Pod disappear.

        The container now belongs to whichever instance holds the lease, so
        stopping it here would be the very cross-instance kill this store exists
        to prevent. Only our host-side handle goes away.

        ``expected_epoch`` guards callers whose "we lost it" decision came from a
        store round trip made outside the lock. An acquire **mid-flight** counts
        too: its ``take()`` can already have made the takeover durable while the
        epoch is still unwritten, so the epoch alone would let a stale decision
        through (see ``_publish_ownership``). An acquire that re-took the lease
        in that window has already handed the sandbox to a turn — and, on the
        reuse path, handed out the *same* tracked client, so no object-identity
        check would notice. Dropping it then closes a client mid-turn and leaves
        the agent holding an id whose tool calls fail until the next turn.

        ``gone_info`` ties a Pod observation to the exact cached incarnation.
        Do not send shell cleanup to a Service that can now select another Pod.
        """
        with self._lock:
            # A warm teardown deliberately keeps its entry visible until the
            # backend stop succeeds. Its own `del:` marker makes `renew()` report
            # LOST, but that is not a peer takeover and must not pop the retained
            # entry — especially when the stop fails and the container remains
            # live for retry/reclaim. The teardown path removes it on success.
            if sandbox_id in self._local_teardown:
                logger.debug("Not dropping sandbox %s: this instance is tearing it down", sandbox_id)
                return
            # The in-flight check is deliberately *not* conditional on
            # `expected_epoch`. Today's epoch-less callers (the two
            # `SandboxBeingDestroyedError` handlers) cannot collide with a
            # publish for the same id — `_publish_ownership` has already cleared
            # the mark by the time they run, and acquires for one id are
            # serialized by the per-thread lock — so this changes no current
            # behaviour. It is here because "no epoch supplied" reading as "no
            # guard at all" is how the next caller of a dangerous primitive gets
            # written; an id being acquired right now must never be dropped.
            if sandbox_id in self._acquire_inflight:
                logger.info("Not dropping sandbox %s: an acquire is publishing ownership for it", sandbox_id)
                return
            if expected_epoch is not None and self._acquire_epoch.get(sandbox_id, 0) != expected_epoch:
                logger.info("Not dropping sandbox %s: this instance re-acquired it after the lease check", sandbox_id)
                return
            if gone_info is not None and self._sandbox_infos.get(sandbox_id) is not gone_info and self._warm_pool.get(sandbox_id, (None,))[0] is not gone_info:
                return

            sandbox = self._sandboxes.pop(sandbox_id, None)
            if sandbox is not None and self._local_docker_recovery():
                sandbox.require_runtime_recovery()
            self._sandbox_infos.pop(sandbox_id, None)
            self._active_sandbox_identity.pop(sandbox_id, None)
            self._last_activity.pop(sandbox_id, None)
            self._warm_pool.pop(sandbox_id, None)
            self._warm_pool_identity.pop(sandbox_id, None)
            self._clear_cleanup_pending_locked(sandbox_id)
            self._acquire_epoch.pop(sandbox_id, None)
            for key, mapped_id in list(self._thread_sandboxes.items()):
                if mapped_id == sandbox_id:
                    del self._thread_sandboxes[key]
            # The container is somebody else's now, so it stops counting
            # against this process's budget even though nothing was stopped.
            self._wake_capacity_waiters_locked()

        # Close the host-side HTTP client we are dropping (#2872); the container
        # itself stays up for its new owner.
        if sandbox is not None:
            try:
                if gone_info is None:
                    sandbox.close()
                else:
                    sandbox.close(cleanup_sessions=False)
            except Exception as e:
                logger.warning(f"Error closing sandbox {sandbox_id} after losing its lease: {e}")

    def _cleanup_idle_sandboxes(self, idle_timeout: float) -> None:
        current_time = time.monotonic()
        active_to_destroy = []

        with self._lock:
            # Active sandboxes: tracked via _last_activity
            for sandbox_id, last_activity in self._last_activity.items():
                idle_duration = current_time - last_activity
                if idle_duration > idle_timeout:
                    active_to_destroy.append(sandbox_id)
                    logger.info(f"Sandbox {sandbox_id} idle for {idle_duration:.1f}s, marking for destroy")

        # Destroy active sandboxes (re-verify still idle before acting).
        #
        # The re-verify has to happen in the same critical section as the
        # teardown reservation, which is why it is handed to `_destroy_tracked`
        # as a predicate rather than run here. Checking here and destroying
        # afterwards left a window — widened by this PR from a few instructions
        # to a store round trip, since `destroy()` now claims ownership before it
        # untracks — in which a turn re-acquires the sandbox and then has its
        # container stopped underneath it.
        def still_idle(sandbox_id: str) -> bool:
            last_activity = self._last_activity.get(sandbox_id)
            if last_activity is None:
                # Already released or destroyed by another path — skip.
                logger.info(f"Sandbox {sandbox_id} already gone before idle destroy, skipping")
                return False
            if (time.monotonic() - last_activity) < idle_timeout:
                # Re-acquired (activity updated) since the snapshot — skip.
                logger.info(f"Sandbox {sandbox_id} was re-acquired before idle destroy, skipping")
                return False
            return True

        # One attempt per trigger: a set this pass quarantines is not retried
        # by the same pass, so only what was pending before it started is.
        with self._lock:
            pending_before = list(getattr(self, "_cleanup_pending", {}))

        for sandbox_id in active_to_destroy:
            try:
                logger.info(f"Destroying idle sandbox {sandbox_id}")
                self._destroy_tracked(sandbox_id, still_reapable=lambda sid=sandbox_id: still_idle(sid))
            except Exception as e:
                logger.error(f"Failed to destroy idle sandbox {sandbox_id}: {e}")

        self._retry_all_pending_cleanup(only=pending_before)
        self._reap_expired_warm(idle_timeout)

    def _reap_expired_warm(self, idle_timeout: float | None = None) -> None:
        """Destroy warm entries older than ``idle_timeout``, never a peer's live container."""
        timeout = float(self._config.get("idle_timeout", DEFAULT_IDLE_TIMEOUT) if idle_timeout is None else idle_timeout)
        if timeout <= 0:
            return

        now = time.monotonic()
        expired: list[tuple[str, SandboxInfo]] = []
        with self._lock:
            pending = getattr(self, "_cleanup_pending", {})
            for sandbox_id, (entry, timestamp) in self._warm_pool.items():
                # A set pending cleanup keeps its park timestamp; the idle pass
                # already retried it once (`_retry_all_pending_cleanup`), and one
                # attempt per trigger is the bound. Reaping it again here would
                # pay a second timed-out sequence and double-count the failure.
                if sandbox_id in pending:
                    continue
                if now - timestamp > timeout:
                    expired.append((sandbox_id, entry))

        # Only drop an entry from the warm pool once we know it is really going
        # away. Popping first would lose the container on a refused or
        # unanswerable claim: still running, no longer tracked by anyone. The
        # deferred pop is why the reservation is needed — the entry stays visible
        # to `_reclaim_warm_pool_sandbox` for the whole stop.
        for sandbox_id, entry in expired:
            self._destroy_warm_entry(sandbox_id, entry, reason="idle_timeout", still_reapable=lambda sid=sandbox_id: sid in self._warm_pool)

    def _evict_oldest_warm(self, *, exclude: str | None = None) -> str | None:
        """Evict the oldest warm entry this instance still owns.

        ``exclude`` is the id the caller is about to create. Evicting it would
        stop the very container the acquisition wants and then rebuild it under
        the same name -- a full cold start bought with a teardown. Callers that
        reached the create path with their own id still parked have already
        failed to reclaim it, so the entry is left alone and another candidate
        pays for the capacity instead.
        """
        wait = current_capacity_wait()
        with self._lock:
            if not self._warm_pool:
                return None
            # Snapshot oldest-first under the lock; ownership is resolved outside
            # it, since a claim can be a network round trip and the provider lock
            # guards every acquire path.
            pending = getattr(self, "_cleanup_pending", {})
            # A set whose cleanup did not confirm is the cheapest slot to free
            # and must not sit behind healthy entries, so it is retried first.
            candidates = [(sandbox_id, entry) for sandbox_id, (entry, _) in sorted(self._warm_pool.items(), key=lambda item: (item[0] not in pending, item[1][1])) if sandbox_id != exclude]

        if not candidates:
            # Nothing to evict, so nothing to measure. The admission loop asks
            # again on every pass of a wait, and a phase name opened twice in
            # a turn has its second span measured and then dropped -- so an
            # empty attempt would spend the turn's eviction span on a stop
            # that never happened and leave the real one unaccounted.
            return None

        with phase_span(TurnPhase.SANDBOX_EVICTION):
            for sandbox_id, entry in candidates:
                if wait is not None and wait.stopped():
                    return None  # Nobody is left to stop another sandbox for.
                # "Still in the warm pool?" is the reapable check, and it has to run
                # in the same critical section as the reservation — checking it here
                # and reserving afterwards is exactly the window a reclaim slips
                # through. `_destroy_warm_entry` does both under one lock hold.
                if not self._destroy_warm_entry(sandbox_id, entry, reason="replica_enforcement", still_reapable=lambda sid=sandbox_id: sid in self._warm_pool):
                    continue
                record_eviction()
                return sandbox_id

        return None

    def _hand_on_unfinished_cleanup(self, sandbox_id: str) -> None:
        """A cleanup gave a set up that somebody waiting for a place could still finish; called once it is free to retry.

        A caller that itself goes on waiting tells nobody, or its own wake would keep it spinning.
        After a shutdown nobody renews the lease such a cleanup took back, so it goes.
        """
        if getattr(self, "_admission_closed", False):
            self._let_go_unconfirmed(sandbox_id)
        wait = current_capacity_wait()
        with self._lock:
            if sandbox_id in getattr(self, "_cleanup_pending", {}) and (wait is None or wait.stopped() or time.monotonic() >= wait.until):
                self._wake_capacity_waiters_locked()

    def _evict_when_removed(self, wait: CapacityWait, seen: int) -> str | None:
        """Finish a set Docker was still removing, as soon as Docker is done and within the caller's budget.

        Only after nothing else could be evicted. A wake since ``seen`` ends it, as it
        would end the sleep this takes the place of: a place may be free elsewhere.
        No lock is held; another caller finds the set reserved and goes on without it.
        """
        wait.finishing = lambda: wait.stopped() or getattr(self, "_capacity_changes", 0) != seen
        try:
            for sandbox_id in sorted(wait.removing):
                if wait.finishing():
                    break
                if self._retry_pending_cleanup(sandbox_id, reason="replica_enforcement") is DestroyOutcome.ABSENT:
                    record_eviction()
                    return sandbox_id
            return None
        finally:
            wait.finishing = None

    # ── Signal handling ──────────────────────────────────────────────────

    def _register_signal_handlers(self) -> None:
        """Register signal handlers for graceful shutdown.

        Handles SIGTERM, SIGINT, and SIGHUP (terminal close) to ensure
        sandbox containers are cleaned up even when the user closes the terminal.
        A host that owns sandbox shutdown (the Gateway lifespan) keeps SIGTERM
        and SIGINT: it drains in-flight runs before shutting the provider down,
        and this synchronous teardown would run first on the event-loop thread.
        SIGHUP keeps the fallback because uvicorn does not handle it.
        """
        if self._storage_host() is not None:
            # The Gateway owns asynchronous teardown. Its owner loop must keep
            # running while prewarm workers await fresh admission callbacks.
            return
        self._original_sigterm = signal.getsignal(signal.SIGTERM)
        self._original_sigint = signal.getsignal(signal.SIGINT)
        self._original_sighup = signal.getsignal(signal.SIGHUP) if hasattr(signal, "SIGHUP") else None
        signums = [] if host_owns_sandbox_shutdown() else [signal.SIGTERM, signal.SIGINT]
        if hasattr(signal, "SIGHUP"):
            signums.append(signal.SIGHUP)

        def signal_handler(signum, frame):
            host = self._storage_host()
            if host is None or not host.is_owner_loop:
                try:
                    self.shutdown()
                except Exception:
                    logger.exception("Sandbox shutdown failed while handling signal %s; forwarding signal", signum)
            if signum == signal.SIGTERM:
                original = self._original_sigterm
            elif hasattr(signal, "SIGHUP") and signum == signal.SIGHUP:
                original = self._original_sighup
            else:
                original = self._original_sigint
            if callable(original):
                original(signum, frame)
            elif original == signal.SIG_DFL:
                signal.signal(signum, signal.SIG_DFL)
                signal.raise_signal(signum)

        try:
            for signum in signums:
                signal.signal(signum, signal_handler)
        except ValueError:
            logger.debug("Could not register signal handlers (not main thread)")

    # ── Thread locking (in-process) ──────────────────────────────────────

    def _sandbox_id_for_thread(self, thread_id: str | None, user_id: str | None) -> str:
        from deerflow.spaces.chat_paths import ChatStoragePaths

        sandbox_id = self._sandbox_id_for_thread_base(thread_id, user_id)
        paths = get_paths()
        if self._managed_pool_required() and isinstance(paths, ChatStoragePaths) and not paths.has_personal_files:
            # An unqualified peer's mountless chat must never collide with a
            # native container, including between discovery and Docker create.
            return hashlib.sha256(f"mountless:{self._owner_id}:{sandbox_id}".encode()).hexdigest()[:16]
        if thread_id and not isinstance(self._backend, RemoteSandboxBackend):
            logical_id = sandbox_data_thread_id(thread_id)
            if logical_id != logical_id.lower():
                directory = paths.thread_dir(logical_id, user_id=self._effective_acquire_user_id(user_id))
                if directory.name.startswith("~"):
                    # Containers retain their original bind mounts across a Gateway restart.
                    return hashlib.sha256(f"encoded-thread-dir:{sandbox_id}".encode()).hexdigest()[:16]
        return sandbox_id

    def _sandbox_id_for_thread_base(self, thread_id: str | None, user_id: str | None) -> str:
        """Return deterministic IDs for thread sandboxes and random IDs otherwise."""
        if not thread_id:
            return str(uuid.uuid4())[:8]
        effective_user_id = self._effective_acquire_user_id(user_id)
        skills_container_path = self._configured_skills_container_path()
        if self._thread_skill_projection_active(thread_id, effective_user_id):
            return self._policy_scoped_sandbox_id(
                thread_id,
                effective_user_id,
                skills_container_path,
            )
        # Preserve the historic deterministic ID for the default root while
        # preventing a custom-root Pod/container from being reused after the
        # configured mount destination changes.
        if skills_container_path != DEFAULT_SKILLS_CONTAINER_PATH:
            return self._custom_root_sandbox_id(
                thread_id,
                effective_user_id,
                skills_container_path,
            )
        return self._deterministic_sandbox_id(thread_id, effective_user_id)

    def _reuse_in_process_sandbox(self, thread_id, *, user_id=None, post_lock=False):
        with self._owner_admission_scope(self._effective_acquire_user_id(user_id)):
            return self._reuse_in_process_sandbox_in_owner(thread_id, user_id=user_id, post_lock=post_lock)

    def _reuse_in_process_sandbox_in_owner(self, thread_id: str | None, *, user_id: str | None = None, post_lock: bool = False) -> str | None:
        """Reuse an active in-process sandbox for a thread if one is still tracked."""
        if thread_id is None:
            return None

        effective_user_id = self._effective_acquire_user_id(user_id)
        key = self._thread_key(thread_id, effective_user_id)
        root_scoped_identity = (
            self._thread_skill_projection_active(
                thread_id,
                effective_user_id,
            )
            or self._configured_skills_container_path() != DEFAULT_SKILLS_CONTAINER_PATH
        )
        expected_id = self._sandbox_id_for_thread(thread_id, effective_user_id)
        stale_id: str | None = None
        with self._lock:
            self._require_runtime_admission()
            if key not in self._thread_sandboxes:
                return None

            existing_id = self._thread_sandboxes[key]
            if root_scoped_identity and existing_id != expected_id:
                stale_id = existing_id
                info = self._sandbox_infos.get(existing_id)
                client = self._sandboxes.get(existing_id)
            elif self._being_torn_down_locally(existing_id):
                # A reaper thread in this process is stopping this container.
                # Same answer as a peer's `del:` lease: cold-start instead.
                logger.info("Cached sandbox %s is being destroyed by this instance; not reusing it", existing_id)
                return None
            elif existing_id in getattr(self, "_cleanup_pending", {}):
                # Its cleanup did not confirm: the warm reclaim below retries
                # it and refuses if it is still not gone.
                logger.info("Cached sandbox %s is pending cleanup; not reusing it", existing_id)
                return None
            elif existing_id in self._sandboxes:
                info = self._sandbox_infos.get(existing_id)
                client = self._sandboxes[existing_id]
            else:
                del self._thread_sandboxes[key]
                return None

        if self._local_recovery_required(client) and not self._recover_local_client(client, info):
            return None

        if stale_id is not None:
            logger.info(
                "Replacing sandbox %s with expected identity %s for user/thread %s/%s",
                stale_id,
                expected_id,
                effective_user_id,
                thread_id,
            )
            if self.requires_managed_chat_storage_validation:
                self._retire_chat_candidate(stale_id, client, info)
            elif not self._destroy_tracked(stale_id, still_reapable=lambda: self._thread_sandboxes.get(key) == stale_id):
                raise SandboxPolicyReplacementDeferredError(stale_id, reason="has an outdated skills identity but is still in use or cannot be destroyed; retry shortly")
            return None

        if self.requires_managed_chat_storage_validation:
            try:
                self.validate_storage_candidate(existing_id, thread_id=thread_id, user_id=effective_user_id)
            except SandboxClientUnavailableError:
                self._recover_local_client(client, info)
                return None
            except ChatMountMismatch:
                with self._lock:
                    client = self._sandboxes.get(existing_id)

                self._retire_chat_candidate(existing_id, client, info)
                return None

        self._assert_managed_container(info)
        if isinstance(self._backend, RemoteSandboxBackend):
            if info is None:
                raise RuntimeError("Remote sandbox cache cannot establish its runtime identity")
            if self._recheck_remote_thread_data(thread_id, info, user_id=effective_user_id) is None:
                return None
        if info is not None:
            self._check_sandbox_reuse_policy(info, effective_user_id)
            if info.requires_replacement:
                if self._recycle_fenced_tracked_sandbox(existing_id):
                    return None
                raise SandboxPolicyReplacementDeferredError(
                    existing_id,
                    reason="is quarantined or carries an incompatible policy and its fenced recycle did not complete; retry shortly",
                )
        with self._lock:
            recycle_candidate = self._sandboxes.get(existing_id)
        if recycle_candidate is not None and getattr(recycle_candidate, "requires_container_recycle", False) is True:
            if self._recycle_fenced_tracked_sandbox(existing_id):
                return None
            raise SandboxPolicyReplacementDeferredError(
                existing_id,
                reason="is quarantined after an uncertain shell outcome and its fenced recycle did not complete; retry shortly",
            )

        alive = self._check_tracked_sandbox_alive(existing_id, info) if info is not None else True
        if alive is False:
            if self._local_docker_recovery():
                client.require_runtime_recovery()
                self._recover_local_client(client, info)
                return None
            if isinstance(self._backend, RemoteSandboxBackend) and self._recheck_remote_thread_data(thread_id, info, user_id=effective_user_id) is None:
                return None
            self._drop_unhealthy_sandbox(
                existing_id,
                "in-process cache failed health check",
                expected_info=info,
            )
            return None

        with self._lock:
            if self._thread_sandboxes.get(key) != existing_id:
                return None
            if existing_id not in self._sandboxes:
                self._thread_sandboxes.pop(key, None)
                return None

            suffix = " (post-lock check)" if post_lock else ""
            logger.info(f"Reusing in-process sandbox {existing_id} for user/thread {effective_user_id}/{thread_id}{suffix}")
            self._last_activity[existing_id] = time.monotonic()

        # Fail closed: an OwnershipBackendError propagates rather than handing out
        # a sandbox we could not publish ownership for.
        try:
            self._publish_ownership(existing_id)
        except SandboxBeingDestroyedError:
            # A peer is stopping this container. Drop it and let the caller
            # discover-or-create a fresh one instead of handing over a sandbox
            # that is about to disappear.
            logger.info("Cached sandbox %s is being destroyed by another instance; not reusing it", existing_id)
            self._forget_lost_sandbox(existing_id)
            return None

        self._assert_managed_container(info)
        if info is not None:
            self._check_sandbox_reuse_policy(info, effective_user_id)
            if info.requires_replacement:
                raise SandboxPolicyReplacementDeferredError(existing_id)
        with self._lock:
            self._assert_managed_publication(info)
            if self._being_torn_down_locally(existing_id):
                # The first reservation check ran before the backend health
                # check and ownership round trip. A local reaper can win while
                # either is in flight, and it deliberately keeps the entry in
                # `_sandboxes` until its destroy claim succeeds. Membership
                # alone therefore cannot prove this id is still safe to return.
                logger.info("Cached sandbox %s was reserved for teardown while publishing ownership; not reusing it", existing_id)
                return None
            if existing_id not in self._sandboxes:
                # Dropped while we were publishing. The intent mark closes the
                # window *inside* `_publish_ownership`, but not the gap before
                # it: until the mark is set a renewal's `LOST` is both current
                # and correct — the peer really did hold the lease — so the
                # forget legitimately runs and closes this client. Returning the
                # id anyway would hand back a sandbox whose `get()` is `None`.
                # Fall through instead; the caller re-discovers and builds a
                # fresh client, and the lease we just took is already ours.
                logger.info("Cached sandbox %s was dropped while publishing ownership; falling through to discovery", existing_id)
                return None
            if getattr(self._sandboxes[existing_id], "requires_container_recycle", False) is True:
                raise SandboxPolicyReplacementDeferredError(
                    existing_id,
                    reason="became quarantined while ownership was published; the next acquire recycles it",
                )
        record_acquisition_source(AcquisitionSource.IN_PROCESS)
        return existing_id

    def _recycle_fenced_tracked_sandbox(self, sandbox_id: str) -> bool:
        """Destroy a fenced sandbox still tracked by this instance (inline recycle).

        A failed ``release()`` recycle leaves the sandbox tracked with its fence
        marked, and neither orphan reconciliation nor the idle reaper owns tracked
        active entries — deferring here would fail every acquire until some later
        release retried. Recycling inline turns that wedge into one slow acquire.
        A live execution holder turns the answer back into a deferral: destroying
        the runtime under a running run would tear it down mid-turn, so the
        recycle waits for the holders to finish — their release retries it, and
        a later acquire retries inline if that failed too.
        Returns True when the residue is gone and the caller may fall through to
        discovery/create; False when the destroy did not complete (the fence is
        retained and the caller must defer).
        """
        with self._lock:
            sandbox = self._sandboxes.get(sandbox_id)
            info = self._sandbox_infos.get(sandbox_id)
        if sandbox is None:
            return True
        try:
            # Persist genuine uncertainty even when a live holder postpones
            # destruction. Pending creates never reach this path on their own.
            if getattr(sandbox, "requires_container_recycle", False) is True:
                if info is None:
                    raise RuntimeError(f"Cannot quarantine sandbox {sandbox_id} without its runtime metadata")
                info.requires_replacement = True
                self._quarantine_store().mark(info)
            return self._destroy_tracked(sandbox_id, still_reapable=lambda: self._sandboxes.get(sandbox_id) is sandbox)
        except Exception:
            logger.warning("Failed to recycle fenced sandbox %s during acquire; deferring", sandbox_id, exc_info=True)
            return False

    def _reclaim_warm_pool_sandbox(self, thread_id, sandbox_id, *, user_id=None, post_lock=False):
        with self._owner_admission_scope(self._effective_acquire_user_id(user_id)):
            return self._reclaim_warm_pool_sandbox_in_owner(thread_id, sandbox_id, user_id=user_id, post_lock=post_lock)

    def _reclaim_warm_pool_sandbox_in_owner(
        self,
        thread_id: str | None,
        sandbox_id: str,
        *,
        user_id: str | None = None,
        post_lock: bool = False,
    ) -> str | None:
        """Promote a warm-pool sandbox back to active tracking if available."""
        if thread_id is None:
            return None

        effective_user_id = self._effective_acquire_user_id(user_id)
        key = self._thread_key(thread_id, effective_user_id)
        # Identity first, as on every other promote path: a collision is
        # refused without driving a destroy. Then a set whose cleanup did not
        # confirm is retried before anything else happens under its id: gone
        # now means the id is free to create; still not gone means the
        # acquisition is refused, never a half-removed set.
        with self._lock:
            self._require_runtime_admission()
            if sandbox_id in self._warm_pool:
                self._assert_warm_identity_available_locked(sandbox_id, key)
        with removal_rule(KnownPending()):
            retried = self._retry_pending_cleanup(sandbox_id, reason="reacquisition")
        if retried is not None and retried is not DestroyOutcome.ABSENT:
            raise SandboxBeingDestroyedError(sandbox_id)
        with self._lock:
            if sandbox_id not in self._warm_pool:
                return None
            self._assert_warm_identity_available_locked(sandbox_id, key)
            if self._being_torn_down_locally(sandbox_id):
                # The entry deliberately stays in `_warm_pool` for the whole stop
                # (so a refused claim does not lose the container), so pool
                # membership alone does not mean it is reclaimable.
                logger.info("Warm-pool sandbox %s is being destroyed by this instance; not reclaiming it", sandbox_id)
                return None

            info, _ = self._warm_pool[sandbox_id]
            if getattr(info, "_bootstrap_accounting_only", False):
                # Physical facts charge capacity; ordinary discovery must
                # qualify the endpoint and policy before constructing a client.
                return None

        try:
            self._assert_managed_container(info)
        except StorageHostUnqualified:
            if self._local_docker_recovery() and self._retire_missing_local_warm_entry(info):
                return None
            raise
        if isinstance(self._backend, RemoteSandboxBackend):
            if self._recheck_remote_thread_data(thread_id, info, user_id=effective_user_id) is None:
                return None
        self._check_sandbox_reuse_policy(info, effective_user_id)
        if info.requires_replacement:
            if not self._destroy_warm_entry(
                sandbox_id,
                info,
                reason="incompatible provisioning policy",
                still_reapable=lambda: self._warm_pool.get(sandbox_id, (None,))[0] is info,
            ):
                raise SandboxPolicyReplacementDeferredError(sandbox_id)
            return None

        alive = self._check_tracked_sandbox_alive(sandbox_id, info)
        if alive is False:
            if self._local_docker_recovery():
                if self._retire_missing_local_warm_entry(info):
                    return None
                raise SandboxRecoveryDeferredError("The previous sandbox endpoint could not be verified. Retry after the sandbox is ready.")
            if isinstance(self._backend, RemoteSandboxBackend) and self._recheck_remote_thread_data(thread_id, info, user_id=effective_user_id) is None:
                return None
            self._drop_unhealthy_sandbox(
                sandbox_id,
                "warm-pool cache failed health check",
                expected_info=info,
            )
            return None

        # Publish ownership before the warm → active transition: a raise here must
        # not leave the sandbox tracked as active but unowned (a peer would see an
        # orphan and reap it mid-turn). On failure the entry stays warm and this
        # instance keeps its existing lease.
        try:
            self._publish_ownership(sandbox_id)
        except SandboxBeingDestroyedError:
            logger.info("Warm-pool sandbox %s is being destroyed by another instance; not reclaiming it", sandbox_id)
            self._forget_lost_sandbox(sandbox_id)
            return None

        self._assert_managed_container(info)
        self._check_sandbox_reuse_policy(info, effective_user_id)
        if info.requires_replacement:
            raise SandboxPolicyReplacementDeferredError(sandbox_id)
        with self._lock:
            if self._being_torn_down_locally(sandbox_id):
                # Re-checked, because the first check was before the round trip.
                # A reaper can reserve *after* our `take()` — the warm entry is
                # still there, since its pop is deferred until the stop returns —
                # then claim `del:` (which succeeds: the lease is ours, we just
                # took it) and stop the container. Whichever pop lands first
                # decides, and if ours does we install a client for a container
                # that is already stopped.
                logger.info("Warm-pool sandbox %s was claimed for teardown while publishing ownership; not reclaiming it", sandbox_id)
                return None
            self._assert_warm_identity_available_locked(sandbox_id, key)
            # Leave the entry warm for shutdown's own warm-pool teardown.
            self._raise_if_shutting_down()
            warm_item = self._warm_pool.get(sandbox_id)
            if warm_item is not None:
                self._assert_managed_publication(warm_item[0])
            if warm_item is None or warm_item[0] is not info:
                # A different entry has not passed the reuse checks above.
                return None
            self._warm_pool.pop(sandbox_id)
            self._warm_pool_identity.pop(sandbox_id, None)
            parked_at = warm_item[1]
            # A claimed prewarm is an ordinary sandbox from here on: the mark
            # goes, so the claim timeout never applies to it again.
            prewarmed_at = parked_at if self._is_unclaimed_prewarm_locked(sandbox_id, info) else None
            self._forget_prewarm_unclaimed_locked(sandbox_id)
            sandbox = self._new_client(sandbox_id, info)
            if info.default_shell_state is not None:
                sandbox.restore_default_shell(info.default_shell_state)
                info.default_shell_state = None
            self._sandboxes[sandbox_id] = sandbox
            self._sandbox_infos[sandbox_id] = info
            getattr(self, "_cleanup_retry_ids", set()).discard(sandbox_id)
            self._active_sandbox_identity[sandbox_id] = key
            self._last_activity[sandbox_id] = time.monotonic()
            self._thread_sandboxes[key] = sandbox_id

        if prewarmed_at is not None:
            logger.info("Sandbox %s was built %.1fs ahead of this turn and reclaimed warm", sandbox_id, time.monotonic() - prewarmed_at)
        suffix = " (post-lock check)" if post_lock else f" at {info.sandbox_url}"
        logger.info(f"Reclaimed warm-pool sandbox {sandbox_id} for user/thread {effective_user_id}/{thread_id}{suffix}")
        record_acquisition_source(AcquisitionSource.WARM_RECLAIM)
        return sandbox_id

    def _recheck_cached_sandbox(self, thread_id: str, sandbox_id: str, *, user_id: str) -> str | None:
        """Re-check in-memory caches after acquiring the cross-process file lock."""
        return self._reuse_in_process_sandbox(thread_id, user_id=user_id, post_lock=True) or self._reclaim_warm_pool_sandbox(
            thread_id,
            sandbox_id,
            user_id=user_id,
            post_lock=True,
        )

    def _register_discovered_sandbox(self, thread_id, info, *, user_id):
        with self._owner_admission_scope(user_id):
            return self._register_discovered_sandbox_in_owner(thread_id, info, user_id=user_id)

    def _register_discovered_sandbox_in_owner(self, thread_id: str, info: SandboxInfo, *, user_id: str) -> str:
        """Track a sandbox discovered through the backend.

        Raises:
            SandboxBeingDestroyedError: discovery found the container still
                running, but a peer is stopping it. Deliberately propagated
                rather than swallowed: falling through to create would collide
                with the not-yet-removed container name, and handing this one to
                an agent is exactly the mid-turn death (#4206) the store exists to
                prevent. The window is a peer's in-flight container stop, so the
                thread's next turn discovers nothing and cold-starts cleanly.
        """
        self._assert_managed_container(info)
        self._check_sandbox_reuse_policy(info, user_id)
        if info.requires_replacement:
            raise SandboxPolicyReplacementDeferredError(info.sandbox_id)
        key = self._thread_key(thread_id, user_id)
        with self._lock:
            self._require_runtime_admission()
            if self._being_torn_down_locally(info.sandbox_id):
                # Discovery is the fall-through once the caches miss, so it is
                # also the path a reaper's own untracking opens up. `take()` would
                # only refuse this once the reaper's `del:` claim has landed;
                # until then it succeeds against our own lease.
                raise SandboxBeingDestroyedError(info.sandbox_id)
            self._assert_active_identity_available_locked(info.sandbox_id, key)
            self._assert_warm_identity_available_locked(info.sandbox_id, key)

        sandbox = self._new_client(info.sandbox_id, info)
        # Ownership first, so a failure cannot leave a tracked-but-unowned sandbox.
        # There is no container to roll back (we did not create it), but the
        # host-side HTTP client constructed above is ours and must not leak —
        # same close-on-failure as `_register_created_sandbox`.
        try:
            self._publish_ownership(info.sandbox_id)
            self._assert_managed_container(info)
            self._check_sandbox_reuse_policy(info, user_id)
            if info.requires_replacement:
                raise SandboxPolicyReplacementDeferredError(info.sandbox_id)
            with self._lock:
                self._assert_managed_publication(info)
                self._assert_bootstrap_replacement_locked(info)
                if self._being_torn_down_locally(info.sandbox_id):
                    # The pre-publish reservation check is only an early-out: a
                    # local reaper can reserve the id during the store round
                    # trip. Do not install a client for a container that reaper
                    # has already committed to stopping.
                    raise SandboxBeingDestroyedError(info.sandbox_id)
                self._assert_active_identity_available_locked(info.sandbox_id, key)
                self._assert_warm_identity_available_locked(info.sandbox_id, key)
                self._raise_if_shutting_down()
                # Active and warm are exclusive states, and only this insert can
                # violate that: a warm entry for the same id is stale the moment
                # the id becomes active. Leaving it there gives the container two
                # reapers — `_reap_expired_warm` judges it by the warm timestamp
                # and never looks at `_last_activity`, so it stops a container an
                # agent is actively using while `_sandboxes` still hands out its
                # client.
                self._warm_pool.pop(info.sandbox_id, None)
                self._warm_pool_identity.pop(info.sandbox_id, None)
                self._sandboxes[info.sandbox_id] = sandbox
                self._sandbox_infos[info.sandbox_id] = info
                getattr(self, "_cleanup_retry_ids", set()).discard(info.sandbox_id)
                self._active_sandbox_identity[info.sandbox_id] = key
                self._last_activity[info.sandbox_id] = time.monotonic()
                self._thread_sandboxes[key] = info.sandbox_id
        except Exception:
            try:
                sandbox.close()
            except Exception as e:
                logger.warning(f"Error closing sandbox {info.sandbox_id} after failed ownership publish: {e}")
            raise

        logger.info(f"Discovered existing sandbox {info.sandbox_id} for user/thread {user_id}/{thread_id} at {info.sandbox_url}")
        record_acquisition_source(AcquisitionSource.DISCOVERED)
        return info.sandbox_id

    def _register_created_sandbox(self, thread_id, sandbox_id, info, *, user_id=None):
        with self._owner_admission_scope(self._effective_acquire_user_id(user_id)):
            return self._register_created_sandbox_in_owner(thread_id, sandbox_id, info, user_id=user_id)

    def _new_client(self, sandbox_id: str, info: SandboxInfo) -> AioSandbox:
        sandbox = AioSandbox(
            id=sandbox_id,
            base_url=info.sandbox_url,
            request_headers=info.request_headers,
            default_command_timeout=self._config.get("command_timeout", AioSandbox._DEFAULT_HARD_TIMEOUT),
            max_bash_sessions=self._config.get("max_bash_sessions", 50),
            lark_cli_broker=info.lark_cli_broker,
        )
        if self._local_docker_recovery():
            sandbox._guard_mutable_runtime_endpoint = True
        return sandbox

    def _register_created_sandbox_in_owner(self, thread_id: str | None, sandbox_id: str, info: SandboxInfo, *, user_id: str | None = None) -> str:
        """Track a newly-created sandbox in the active maps."""
        sandbox: AioSandbox | None = None
        # Everything after backend.create belongs to the same rollback boundary.
        # Creation can return an existing Pod, so cleanup must still respect
        # peer ownership and this provider's active/warm reservations.
        try:
            self._assert_managed_container(info, teardown=True)
            self._check_sandbox_reuse_policy(info, self._effective_acquire_user_id(user_id))
            if info.requires_replacement:
                raise SandboxPolicyReplacementDeferredError(sandbox_id)
            sandbox = self._new_client(sandbox_id, info)
            key = self._thread_key(thread_id, self._effective_acquire_user_id(user_id)) if thread_id else None
            with self._lock:
                if self._being_torn_down_locally(sandbox_id):
                    # A reaper reserved this id after the create started (the
                    # readiness wait is long): the container is its to finish.
                    raise SandboxBeingDestroyedError(sandbox_id)
                if key is not None:
                    self._assert_active_identity_available_locked(sandbox_id, key)
                    self._assert_warm_identity_available_locked(sandbox_id, key)
            self._publish_ownership(sandbox_id)
            self._assert_managed_container(info)

            with self._lock:
                self._assert_managed_publication(info)
                self._assert_bootstrap_replacement_locked(info)
                if self._being_torn_down_locally(sandbox_id):
                    # Re-checked after the store round trip, as on the discover
                    # and warm paths: the reservation can land during `take()`.
                    raise SandboxBeingDestroyedError(sandbox_id)
                if key is not None:
                    self._assert_active_identity_available_locked(sandbox_id, key)
                    self._assert_warm_identity_available_locked(sandbox_id, key)
                # A create that outlived shutdown's snapshot rolls back below.
                self._raise_if_shutting_down()
                # Same exclusivity rule as the discover path. A confirmed
                # creation supersedes any pending-cleanup mark under the id.
                self._warm_pool.pop(sandbox_id, None)
                self._warm_pool_identity.pop(sandbox_id, None)
                self._clear_cleanup_pending_locked(sandbox_id)
                self._sandboxes[sandbox_id] = sandbox
                self._sandbox_infos[sandbox_id] = info
                getattr(self, "_cleanup_retry_ids", set()).discard(sandbox_id)
                self._active_sandbox_identity[sandbox_id] = key
                self._last_activity[sandbox_id] = time.monotonic()
                if key is not None:
                    self._thread_sandboxes[key] = sandbox_id
        except Exception:
            logger.error(
                "Could not register new sandbox %s; attempting ownership-fenced cleanup",
                sandbox_id,
            )
            if sandbox is not None:
                try:
                    sandbox.close()
                except Exception as e:
                    logger.warning(f"Error closing sandbox {sandbox_id} during ownership rollback: {e}")
            self._cleanup_failed_creation(sandbox_id, info)
            raise

        logger.info(f"Created sandbox {sandbox_id} for thread {thread_id} at {info.sandbox_url}")
        return sandbox_id

    def _check_tracked_sandbox_alive(self, sandbox_id: str, info: SandboxInfo) -> bool | None:
        """Return whether a tracked sandbox appears alive, or None if unknown."""
        try:
            alive = self._backend.is_alive(info)
        except Exception as e:
            logger.warning(f"Failed to check sandbox {sandbox_id} health: {e}")
            alive = None
        if isinstance(self._backend, RemoteSandboxBackend) and alive is not True:
            raise SandboxRecoveryDeferredError("The remote sandbox could not be verified. Retry after the sandbox is ready.")
        return alive

    def _remove_tracked_sandbox(
        self,
        sandbox_id: str,
        *,
        expected_info: SandboxInfo | None = None,
    ) -> tuple[Sandbox | None, SandboxInfo | None, bool]:
        """Remove a sandbox from in-process tracking maps.

        When expected_info is provided, removal only happens if the currently
        tracked active or warm-pool entry is the exact info object that was
        checked. This prevents a stale health-check result from deleting a
        freshly recreated sandbox with the same deterministic id.
        """
        thread_keys_to_remove: list[tuple[str, str]] = []

        with self._lock:
            active_info = self._sandbox_infos.get(sandbox_id)
            warm_item = self._warm_pool.get(sandbox_id)
            warm_info = warm_item[0] if warm_item is not None else None
            if expected_info is not None and active_info is not expected_info and warm_info is not expected_info:
                return None, None, False

            sandbox = self._sandboxes.pop(sandbox_id, None)
            info = self._sandbox_infos.pop(sandbox_id, None)
            self._active_sandbox_identity.pop(sandbox_id, None)
            thread_keys_to_remove = [key for key, sid in self._thread_sandboxes.items() if sid == sandbox_id]
            for key in thread_keys_to_remove:
                del self._thread_sandboxes[key]
            self._last_activity.pop(sandbox_id, None)
            self._acquire_epoch.pop(sandbox_id, None)
            if info is None and sandbox_id in self._warm_pool:
                info, _ = self._warm_pool.pop(sandbox_id)
            else:
                self._warm_pool.pop(sandbox_id, None)
            self._warm_pool_identity.pop(sandbox_id, None)
            self._clear_cleanup_pending_locked(sandbox_id)
            self._wake_capacity_waiters_locked()

        return sandbox, info, True

    @native_cleanup()
    def _drop_unhealthy_sandbox(self, sandbox_id: str, reason: str, *, expected_info: SandboxInfo | None = None) -> None:
        """Remove and destroy a sandbox after a definitive failed health check."""
        # Reserved for the whole path, not just the stop: this one untracks
        # first, so between the untrack and the `del:` claim an acquire misses
        # the caches and falls through to discovery, where `take()` still
        # succeeds against our own lease.
        if not self._reserve_local_teardown(sandbox_id, lambda: True):
            record_teardown_attempt()
            record_teardown_refusal()
            logger.info(f"Skipped dropping sandbox {sandbox_id}: already being torn down by this instance")
            return
        try:
            self._drop_unhealthy_reserved(sandbox_id, reason, expected_info=expected_info)
        finally:
            self._finish_local_teardown(sandbox_id)

    def _drop_unhealthy_reserved(self, sandbox_id: str, reason: str, *, expected_info: SandboxInfo | None = None) -> None:
        sandbox, info, removed = self._remove_tracked_sandbox(sandbox_id, expected_info=expected_info)
        if not removed:
            logger.info(f"Skipped dropping sandbox {sandbox_id}: tracked info changed after health check")
            return

        if sandbox is not None:
            try:
                sandbox.close()
            except Exception as e:
                logger.warning(f"Error closing unhealthy sandbox {sandbox_id}: {e}")

        if info is not None:
            # Gate this like every other reap path. The container failed a
            # definitive health check, but "definitively dead to us" is not proof
            # it is ours: a peer may have replaced the container behind this id,
            # in which case stopping it is the cross-instance kill again.
            record_teardown_attempt()
            if self._claim_ownership(sandbox_id, for_destroy=True):
                # Held like the other two stop paths: this one untracks before
                # claiming, so `_renew_owned_leases` cannot see the id either
                # and nothing else would refresh the marker. The heartbeat
                # releases the marker on exit (success or failure), so there is
                # no caller-side release to race a late refresh.
                with self._held_teardown_lease(sandbox_id):
                    outcome, _error = self._backend_destroy(info)
                if outcome is DestroyOutcome.ABSENT:
                    record_resource_teardown()
                else:
                    # Dead to us but not gone: keep it tracked for retry rather
                    # than let a half-removed set read as a freed slot.
                    self._quarantine_after_failed_destroy(sandbox_id, info, outcome, identity=None)
            else:
                record_teardown_refusal()
                logger.info("Not destroying unhealthy sandbox %s: owned by another instance", sandbox_id)

        logger.warning(f"Dropped unhealthy sandbox {sandbox_id}: {reason}")

    def _active_count_locked(self) -> int:
        """Return active AIO sandbox count while ``_lock`` is held."""
        return len(self._sandboxes)

    def _backend_destroy(self, info: SandboxInfo) -> tuple[DestroyOutcome, Exception | None]:
        """Run the backend's destroy and say what it established.

        A backend that reports (``DestroyOutcome``) is believed. One that
        predates the contract and returns nothing is trusted as it always
        was: a normal return means absent, an exception means not -- and an
        exception is classified unknown rather than failed, because a raise
        says nothing about which members are gone.
        """
        try:
            with destructive_scope(self, info):
                self._assert_managed_container(info, teardown=True)
                result = self._backend.destroy(info)
        except Exception as e:
            logger.error("Destroy of sandbox %s raised; its resource set is not confirmed absent: %s", info.sandbox_id, type(e).__name__)
            return DestroyOutcome.UNKNOWN, e
        if isinstance(result, DestroyOutcome):
            return result, None
        if result is None:
            return DestroyOutcome.ABSENT, None
        logger.error("Destroy of sandbox %s returned %s instead of a DestroyOutcome; treating the set as not confirmed absent", info.sandbox_id, type(result).__name__)
        return DestroyOutcome.UNKNOWN, None

    def _cleanup_pending_for(self, sandbox_id: str) -> DestroyOutcome | None:
        with self._lock:
            return getattr(self, "_cleanup_pending", {}).get(sandbox_id)

    def _mark_cleanup_pending_locked(self, sandbox_id: str, outcome: DestroyOutcome) -> None:
        pending = getattr(self, "_cleanup_pending", None)
        if pending is None:
            pending = self._cleanup_pending = {}
        pending[sandbox_id] = outcome

    def _clear_cleanup_pending_locked(self, sandbox_id: str) -> None:
        pending = getattr(self, "_cleanup_pending", None)
        if pending is not None:
            pending.pop(sandbox_id, None)

    def _quarantine_after_failed_destroy(self, sandbox_id: str, info: SandboxInfo, outcome: DestroyOutcome, *, identity: tuple[str, str] | None) -> None:
        """Keep a set that is not confirmed absent tracked, owned and unusable.

        It goes (back) into the warm pool so it is counted against the replica
        budget and renewed by the lease thread, and into ``_cleanup_pending``
        so no reclaim hands it out. Ownership is re-established at once rather
        than left to the next renewal tick: the teardown marker was released
        with the stop, and an unowned set past its grace is what a peer's
        reconciliation adopts. A lease a peer already holds is not taken back.
        The set stays tracked and pending even then: every caller runs this
        inside its local teardown reservation, under which
        ``_forget_lost_sandbox`` deliberately does nothing, and a forced drop
        here would misread the heartbeat's own join-timeout marker as a peer.
        Retries refuse against the peer's lease, and the renewal thread drops
        the handle on its next tick outside any reservation.
        """
        record_teardown_failure()
        with self._lock:
            active = sandbox_id in self._sandboxes
            if sandbox_id not in self._warm_pool and not active:
                self._warm_pool[sandbox_id] = (info, time.monotonic())
                self._warm_pool_identity[sandbox_id] = identity
            self._mark_cleanup_pending_locked(sandbox_id, outcome)
        if active:
            # Every destroy path untracks or reserves before it stops, so an
            # active id here means a fence was bypassed. The mark still makes
            # `get` and every acquire refuse the handle; nothing stops it again.
            logger.error("Sandbox %s was destroyed while active; its handle is refused until the set is confirmed absent", sandbox_id)
        logger.warning("Sandbox %s resource set is not confirmed absent (%s); kept tracked for cleanup retry, never handed out", sandbox_id, outcome)
        if not self._refresh_ownership(sandbox_id):
            logger.warning(
                "Sandbox %s is owned by another instance after its failed cleanup; kept tracked and pending, retries will refuse and the renewal thread drops the handle",
                sandbox_id,
            )

    def _retry_pending_cleanup(self, sandbox_id: str, *, reason: str) -> DestroyOutcome | None:
        """Retry the cleanup of a pending set; ``None`` when there is nothing pending.

        The retry runs through the same fenced warm destroy as every other
        reap, so a set a peer has since taken, or one reserved by a reaper in
        this process, is refused rather than stopped underneath its new owner.
        """
        with self._lock:
            pending = getattr(self, "_cleanup_pending", {}).get(sandbox_id)
            if pending is None:
                return None
            parked = self._warm_pool.get(sandbox_id)
            active = sandbox_id in self._sandboxes or sandbox_id in self._sandbox_infos
        if parked is None:
            if active:
                # Never stop a live holder from a stale mark, and never clear
                # the mark because the warm map lacks it: the handle stays
                # refused until an explicit destroy confirms absence.
                logger.error("Sandbox %s is active and pending cleanup; not retried from the reaper, handle refused", sandbox_id)
                return pending
            # Untracked: no info to retry with. Registration, a peer takeover
            # and untracking clear the mark themselves, so this is a stale
            # leftover, not a set; say so rather than refuse the id forever.
            logger.error("Sandbox %s is pending cleanup but tracked nowhere; dropping the stale mark", sandbox_id)
            with self._lock:
                self._clear_cleanup_pending_locked(sandbox_id)
            return None
        entry, _ = parked
        if self._destroy_warm_entry(sandbox_id, entry, reason=reason, still_reapable=lambda: sandbox_id in self._warm_pool):
            return DestroyOutcome.ABSENT
        return self._cleanup_pending_for(sandbox_id) or DestroyOutcome.UNKNOWN

    def _retry_all_pending_cleanup(self, *, only: list[str] | None = None) -> None:
        """Idle-checker pass over every set whose cleanup did not confirm.

        ``only`` restricts the pass to ids that were pending when the caller
        decided (so a set quarantined moments ago by the same trigger is not
        attempted twice); ids no longer pending are skipped either way.
        """
        with self._lock:
            pending = getattr(self, "_cleanup_pending", {})
            pending_ids = [sid for sid in (pending if only is None else only) if sid in pending]
        for sandbox_id in pending_ids:
            try:
                self._retry_pending_cleanup(sandbox_id, reason="cleanup_retry")
            except Exception:
                logger.error("Cleanup retry for sandbox %s raised", sandbox_id, exc_info=True)

    @native_cleanup(refused=False)
    def _destroy_warm_entry(self, sandbox_id: str, entry: SandboxInfo, *, reason: str, still_reapable: Callable[[], bool]) -> bool:
        """Destroy a warm-pool sandbox using AIO-specific backend logging.

        Claiming for destroy is the exclusion against **peers**: the lease is
        marked as a teardown, so a concurrent acquire on another instance is
        refused and the container cannot be re-acquired between this decision and
        the stop. That pairing is what replaced the per-sandbox flock guard. A
        claim that fails — peer-owned or backend unavailable — fails closed and
        we do not destroy.

        It is *not* an exclusion against this process: `claim()` succeeds against
        our own `own:` lease, so a same-process reclaim that ran before it wins
        the container and this stop lands on a turn already using it. The
        reservation is that half, and it is taken before the claim — after it,
        the entry stays visible in `_warm_pool` for the whole stop, so a reclaim
        would otherwise still find it.

        ``still_reapable`` is required rather than defaulting to unconditional:
        the safe default is the one that makes a new call site think about it,
        and this signature deliberately diverges from ``WarmPoolLifecycleMixin``'s
        hook for that reason. Safe because this provider overrides both mixin
        callers (``_evict_oldest_warm`` / ``_reap_expired_warm``); if those
        overrides were ever dropped, the mixin's call would fail loudly here
        rather than silently reopen the window.

        Returns:
            ``True`` when the container was stopped and the caller should drop
            its warm-pool entry; ``False`` when it is still running.
        """
        record_teardown_attempt()

        def _still_this_entry() -> bool:
            # Entry identity, in the reservation's own critical section: a
            # decision made about *entry* (a reaper's snapshot, a pending
            # retry) must not land on a later generation parked under the
            # same name after that decision was taken. Name membership alone
            # cannot tell the two apart.
            current = self._warm_pool.get(sandbox_id)
            return current is not None and current[0] is entry and still_reapable()

        if not self._reserve_local_teardown(sandbox_id, _still_this_entry):
            record_teardown_refusal()
            logger.info("Refusing to destroy warm-pool sandbox %s for %s: reclaimed or replaced by this instance", sandbox_id, reason)
            return False

        try:
            if self._local_docker_recovery() and entry.runtime_recovery_required:
                self._assert_local_recovery_teardown(entry)
            if not self._claim_ownership(sandbox_id, for_destroy=True):
                record_teardown_refusal()
                logger.info("Refusing to destroy warm-pool sandbox %s for %s: owned by another instance", sandbox_id, reason)
                return False

            # The marker must outlast the stop, not the TTL it was written with,
            # and is released by the heartbeat on exit. On a failed stop that
            # release matters just as much — the container is probably still up,
            # so a marker left behind would block its thread from re-acquiring it.
            with self._held_teardown_lease(sandbox_id):
                outcome, _error = self._backend_destroy(entry)
            if outcome is not DestroyOutcome.ABSENT:
                # Not gone. The entry stays parked (its pop is deferred to the
                # stop, so nothing to undo) but is now pending cleanup: counted,
                # owned, retried, never handed out. A refused or failed stop
                # is a failure, not a disappearance, and is logged by reason.
                if reason == "idle_timeout":
                    logger.error(f"Failed to destroy idle warm-pool sandbox {sandbox_id}: {outcome}")
                elif reason == "replica_enforcement":
                    logger.error(f"Failed to destroy warm-pool sandbox {sandbox_id}: {outcome}")
                else:
                    logger.error(f"Failed to destroy warm-pool sandbox {sandbox_id} for {reason}: {outcome}")
                with self._lock:
                    identity = self._warm_pool_identity.get(sandbox_id)
                self._quarantine_after_failed_destroy(sandbox_id, entry, outcome, identity=identity)
                return False

            # Remove the entry here, inside the reservation, rather than leaving
            # it to the caller. Releasing the reservation when the stop returns
            # and popping afterwards leaves a gap in which the container is
            # already stopped, the entry is still in `_warm_pool`, and nothing
            # marks it — so a reclaim picks it up and hands out a dead container.
            # The pop stays deferred relative to the *stop* (a refused or failed
            # stop keeps the entry), just no longer relative to the reservation.
            with self._lock:
                current = self._warm_pool.get(sandbox_id)
                if current is not None and current[0] is entry:
                    self._warm_pool.pop(sandbox_id, None)
                    self._warm_pool_identity.pop(sandbox_id, None)
                    self._wake_capacity_waiters_locked()
                self._clear_cleanup_pending_locked(sandbox_id)
        finally:
            self._finish_local_teardown(sandbox_id)

        # Counted only here, after the backend's destroy returned: an attempt
        # or a refusal above says nothing about whether the container is gone.
        record_resource_teardown()
        if reason == "idle_timeout":
            logger.info(f"Destroyed idle warm-pool sandbox {sandbox_id}")
        elif reason == "replica_enforcement":
            logger.info(f"Destroyed warm-pool sandbox {sandbox_id}")
        else:
            logger.info(f"Destroyed warm-pool sandbox {sandbox_id} for {reason}")
        return True

    # ── Core: acquire / get / release / shutdown ─────────────────────────

    @staticmethod
    def _thread_lock_path(paths, thread_id, sandbox_id, *, user_id):
        from deerflow.spaces.chat_paths import ChatStoragePaths

        if isinstance(paths, ChatStoragePaths):
            from deerflow.spaces.chat_gate import conversation_lock_path

            # One identity across policy IDs; preparing a lock never creates
            # data directories before the cross-process creation fence is held.
            return conversation_lock_path(paths, sandbox_data_thread_id(thread_id), user_id=user_id)
        else:
            logical_id = sandbox_data_thread_id(thread_id)
            paths.ensure_thread_dirs(logical_id, user_id=user_id)
            root = paths.thread_dir(logical_id, user_id=user_id)
        return root / f"{sandbox_id}.lock"

    def _storage_host(self):
        from deerflow.spaces.chat_bridge import get_chat_storage_host

        host = getattr(self, "_chat_storage_host", None)
        if host is not None:
            return host
        installed = get_chat_storage_host()
        if installed is not None:
            with self._lock:
                if getattr(self, "_chat_storage_host", None) is None:
                    self._chat_storage_host = installed
                return self._chat_storage_host
        return None

    def _managed_pool_required(self):
        required = getattr(self, "_managed_runtime_required", None)
        if required is None:
            from deerflow.config.app_config import peek_loaded_app_config

            config = getattr(peek_loaded_app_config(), "storage_spaces", None)
            host = self._storage_host()
            admission = getattr(host, "admission", None)
            if admission is not None:
                with self._lock:
                    current = getattr(self, "_runtime_admission", None)
                    if current is not None and current is not admission:
                        raise SandboxRuntimeAdmissionError("Sandbox lifecycle host binding changed")
                    self._runtime_admission = admission
            required = getattr(host, "pool_runtime_owner", None) is not None or (getattr(config, "enabled", False) is True and getattr(config, "plan", None) is not None)
            self._managed_runtime_required = required
        return required

    def _bind_runtime_admission(self, admission):
        """Bind a cached provider without resetting any physical accounting."""
        if not isinstance(admission, ProviderAdmission):
            raise SandboxRuntimeAdmissionError("Sandbox lifecycle requires its exact admission capability")
        with self._lock:
            current = getattr(self, "_runtime_admission", None)
            if current is not None and current is not admission:
                raise SandboxRuntimeAdmissionError("Sandbox lifecycle capability cannot be replaced")
            admission.bind(self)
            self._runtime_admission = admission
            self._wake_capacity_waiters_locked()

    def _begin_bootstrap_accounting(self, admission):
        """Private owning-host permit for charging qualified primaries, not clients."""
        if not isinstance(admission, ProviderAdmission) or admission is not getattr(self, "_runtime_admission", None):
            raise SandboxRuntimeAdmissionError("Bootstrap accounting belongs to another lifecycle")
        owner = getattr(self, "_pool_runtime_owner", None)
        if owner is None or not self._pool_runtime_current():
            raise StorageHostUnqualified("Bootstrap accounting requires its qualified native runtime")
        owner.assert_provider(self)
        with self._lock:
            revision = admission.require_closed(self)
            previous = getattr(self, "_bootstrap_accounting", None)
            if previous is not None:
                self._require_bootstrap_accounting_locked(previous[0])
                return previous[0]
            token = object()
            self._bootstrap_accounting = (token, admission, owner, self._native_creation, revision)
            self._require_bootstrap_accounting_locked(token)
            return token

    def _require_bootstrap_accounting_locked(self, token):
        permit = getattr(self, "_bootstrap_accounting", None)
        if permit is None or permit[0] is not token or permit[1] is not getattr(self, "_runtime_admission", None):
            raise SandboxRuntimeAdmissionError("Bootstrap accounting permit is no longer current")
        permit[1].require_closed(self, revision=permit[4])
        if permit[2] is not getattr(self, "_pool_runtime_owner", None) or permit[3] is not getattr(self, "_native_creation", None) or not self._pool_runtime_current():
            raise StorageHostUnqualified("Bootstrap accounting lost its native runtime")

    def _end_bootstrap_accounting(self, token):
        """End only this permit; retained physical charges survive its lifetime."""
        with self._lock:
            permit = getattr(self, "_bootstrap_accounting", None)
            if permit is None or permit[0] is not token:
                raise SandboxRuntimeAdmissionError("Bootstrap accounting permit is no longer current")
            self._bootstrap_accounting = None
            opened = permit[1].has_opened()
        if opened:
            # An earlier Gateway can have left sets behind, and without an idle pass nothing else finishes them.
            finish_given_up_teardowns(self)

    def _park_bootstrap_accounting(self, token, info):
        """Charge one original qualified identity without admission or an SDK."""
        if (
            not isinstance(info, SandboxInfo)
            or not isinstance(info.sandbox_id, str)
            or not info.sandbox_id
            or not isinstance(info.container_name, str)
            or not info.container_name
            or not isinstance(info.container_id, str)
            or re.fullmatch(r"[0-9a-f]{64}", info.container_id) is None
            or not isinstance(info.owner, tuple)
            or len(info.owner) != 2
            or any(not isinstance(value, str) or not value for value in info.owner)
            or info.chat_storage_enabled is not True
        ):
            raise StorageHostUnqualified("Bootstrap primary lacks an exact managed identity")
        with self._lock:
            self._require_bootstrap_accounting_locked(token)
            tracked = info.sandbox_id in self._sandbox_infos or info.sandbox_id in self._warm_pool
        with self._owner_admission_scope(info.owner[0]):
            self._assert_managed_container(info)
            if not tracked and not self._adoptable_after_grace(info.sandbox_id, time.time()):
                raise StorageHostUnqualified("Bootstrap primary still belongs to a live owner")
            if not self._claim_ownership(info.sandbox_id):
                raise StorageHostUnqualified("Bootstrap primary ownership could not be claimed")
            self._assert_managed_container(info)
            with self._lock:
                self._require_bootstrap_accounting_locked(token)
                self._assert_managed_publication(info, bootstrap=token)
                if self._being_torn_down_locally(info.sandbox_id) or info.sandbox_id in self._starting:
                    raise StorageHostUnqualified("Bootstrap primary intersects a live lifecycle operation")
                parked = self._warm_pool.get(info.sandbox_id)
                current = self._sandbox_infos.get(info.sandbox_id) or (parked[0] if parked is not None else None)
                if current is not None:
                    if any(getattr(current, key) != getattr(info, key) for key in ("container_id", "container_name", "owner", "native_slots")):
                        raise StorageHostUnqualified("Bootstrap primary conflicts with retained accounting")
                    return
                if info.sandbox_id in self._sandboxes:
                    raise StorageHostUnqualified("Bootstrap primary has an uncorrelated active client")
                info._bootstrap_accounting_only = True
                self._warm_pool[info.sandbox_id] = (info, time.monotonic())
                self._warm_pool_identity[info.sandbox_id] = info.owner
                self._wake_capacity_waiters_locked()

    def _assert_bootstrap_replacement_locked(self, info):
        parked = self._warm_pool.get(info.sandbox_id)
        if parked is not None and getattr(parked[0], "_bootstrap_accounting_only", False) and parked[0].container_id != info.container_id:
            raise StorageHostUnqualified("Native publication cannot erase another accounted primary")

    def _require_runtime_admission(self):
        admission = getattr(self, "_runtime_admission", None)
        if admission is not None:
            admission.require(self)

    @contextlib.contextmanager
    def _acquisition_producer(self):
        token = object()
        with self._lock:
            self._require_runtime_admission()
            producers = getattr(self, "_runtime_producers", None)
            if producers is None:
                producers = self._runtime_producers = set()
            producers.add(token)
        try:
            yield
        finally:
            with self._lock:
                producers.discard(token)
                self._wake_capacity_waiters_locked()

    def _require_bootstrap_producers_drained_locked(self):
        """Pure census precondition; caller owns the metadata lock."""
        gate = getattr(self, "_owner_admissions", None)
        future = getattr(self, "_prewarm_future", None)
        reaper = getattr(self, "_prewarm_reaper_thread", None)
        if (
            getattr(self, "_runtime_producers", None)
            or self._starting
            or getattr(self, "_local_teardown", None)
            or (gate is not None and gate.has_active_locked())
            or (future is not None and not future.done())
            or (reaper is not None and reaper.is_alive())
        ):
            raise StorageRuntimeUnavailable("Submitted sandbox producers have not completely drained")

    def _drain_bootstrap_producers(self):
        """Join submitted work off-loop; preserve every uncertain journal charge."""
        self._stop_prewarm_reaper()
        with self._lock:
            stop = getattr(self, "_prewarm_stop", None)
            if stop is not None:
                stop.set()
        with self._lock:
            while True:
                try:
                    self._require_bootstrap_producers_drained_locked()
                    return
                except StorageRuntimeUnavailable:
                    # Owner-reference completion is independent of a Future's
                    # done flag. Bounded waits also observe those callbacks.
                    self._capacity_gate().wait(timeout=0.1)

    def _close_runtime_admission(self, *, seal=False):
        """Close under the publication lock and wake already waiting callers."""
        with self._lock:
            admission = getattr(self, "_runtime_admission", None)
            if admission is not None:
                if seal:
                    admission.seal()
                else:
                    admission.close()
            self._wake_capacity_waiters_locked()

    def _pool_runtime_current(self):
        owner = getattr(self, "_pool_runtime_owner", None)
        bridge = getattr(self, "_native_creation", None)
        return owner is not None and owner.accepts(self) and isinstance(bridge, NativeCreateBridge) and bridge.ready and bridge.evidence is owner.native_create_evidence and getattr(self._backend, "_native_creation", None) is bridge

    def _install_native_creation(self, evidence, adapter):
        """Qualification owns this operation; no provider metadata lock or SQL."""
        owner = getattr(self, "_pool_runtime_owner", None)
        if owner is None or evidence is not owner.native_create_evidence or evidence.daemon_id != adapter.host_id:
            raise StorageHostUnqualified("Native bridge requires its exact pool lifetime journal and daemon")
        owner.assert_provider(self)
        bridge = getattr(self, "_native_creation", None)
        if bridge is None:
            bridge = NativeCreateBridge(
                evidence=evidence,
                handoffs=NativeCreateHandoffs(daemon_id=evidence.daemon_id, lock=self._lock),
                check_owner=partial(owner.assert_provider, self),
                owner_accepts=partial(owner.accepts, self),
                check_daemon=adapter._same_host,
                admit_native=self._native_admission,
            )
            self._native_creation = bridge
            self._backend._native_creation = bridge
            self._backend._managed_native_required = True
        elif bridge.evidence is not evidence or getattr(self._backend, "_native_creation", None) is not bridge:
            raise StorageHostUnqualified("Native bridge binding changed during runtime qualification")
        bridge.qualify()
        owner.assert_provider(self)

    def _owner_admission_gate(self):
        with self._lock:
            gate = getattr(self, "_owner_admissions", None)
            if gate is None:
                gate = self._owner_admissions = OwnerAdmissions(lock=self._lock)
            return gate

    @contextlib.contextmanager
    def _owner_admission_scope(self, owner_id):
        if not self._managed_pool_required():
            yield None
            return
        gate = self._owner_admission_gate()
        reference = gate.enter(owner_id, borrow=OWNER_ADMISSION.get())
        context = OWNER_ADMISSION.set(reference)
        try:
            yield reference
        finally:
            OWNER_ADMISSION.reset(context)
            gate.end(reference)

    @contextlib.contextmanager
    def _native_admission(self, owner_id, slots):
        with self._owner_admission_scope(owner_id) as reference:
            if reference is not None:
                self._owner_admission_gate().register_slots(reference, slots)
            yield

    @contextlib.asynccontextmanager
    async def _native_retirement_scope(self, owner_id, slot_id):
        """Fence one opaque owner and physical slot through the caller's commit."""
        if not self._managed_pool_required() or not isinstance(self._backend, LocalContainerBackend) or self._backend._runtime != "docker" or not self._pool_runtime_current():
            raise StorageHostUnqualified("Native containment requires its installed local owning runtime")
        gate = self._owner_admission_gate()
        # Pure reservation precedes the first await. No dropped worker can
        # acquire a reservation after its cancelled caller has exited.
        reservation = gate.reserve(owner_id, slot_id)
        scope = NativeRetirementScope(self, gate, reservation, self._native_creation)
        try:
            await await_drained(run_sync_lifecycle_operation(self._retire_native_owner, scope))
            scope.assert_current()
            yield scope
        finally:
            gate.end_retirement(reservation)

    def _native_retirement_check(self, scope):
        scope.assert_current()
        pending = scope.bridge.assert_current()
        reservation = scope.reservation
        eligible_teardowns(scope)
        if any(reservation.slot_id in record.slots for record in scope.bridge.residents.records()):
            raise StorageHostUnqualified("Unfinished original resident resources prevent backing retirement")
        if any(record.owner_id == reservation.owner_id or reservation.slot_id in record.slots for record in pending) or scope.bridge.handoffs.retained_for_retirement(owner_id=reservation.owner_id, slot_id=reservation.slot_id):
            raise StorageHostUnqualified("Unresolved native owner or slot requests prevent containment")
        scope.assert_current()

    def _native_retirement_known(self, scope, observed, *, allow_retained=False):
        """Memory snapshot only; unknown attribution cannot prove absence."""
        owner_id = scope.reservation.owner_id
        if any(not isinstance(entry, NativeSlotContainer) or entry.owner[0] != owner_id or entry.daemon_id != scope.bridge.evidence.daemon_id for entry in observed):
            raise StorageHostUnqualified("Native slot inventory has foreign or ambiguous attribution")
        actual = {entry.sandbox_id: entry for entry in observed}
        if len(actual) != len(observed):
            raise StorageHostUnqualified("Native slot inventory has duplicate sandbox attribution")
        with self._lock:
            if set(self._sandbox_infos) & set(self._warm_pool) or set(self._sandboxes) - set(self._sandbox_infos) or set(getattr(self, "_cleanup_pending", {})) - (set(self._sandbox_infos) | set(self._warm_pool)):
                raise StorageHostUnqualified("Native containment has incomplete or conflicting tracking")
            references = getattr(self, "_starting_admissions", {})
            for sid in self._starting:
                reference = references.get(sid)
                if not scope.gate.admission_current_locked(reference) or reference.owner_id == owner_id or scope.reservation.slot_id in reference._group.slots:
                    raise StorageHostUnqualified("Native containment has unresolved owner or slot starting work")
            entries = {**{sid: item[0] for sid, item in self._warm_pool.items()}, **self._sandbox_infos}
            identities = {**self._warm_pool_identity, **self._active_sandbox_identity}
            for sid, info in entries.items():
                if info.mountless_provider is self and info.chat_storage_enabled is False and not info.native_slots and info.native_container is None:
                    # Only the current provider's positively mountless profile
                    # has no native writer. Persisted absence proves nothing.
                    continue
                identity = identities.get(sid) or info.owner
                if identity is None and getattr(info, "mountless_provider", None) is not self:
                    raise StorageHostUnqualified("Native containment cannot attribute a tracked container")
                relevant = identity is not None and (identity[0] == owner_id or scope.reservation.slot_id in (info.native_slots or ()))
                if relevant:
                    if identity[0] != owner_id:
                        raise StorageHostUnqualified("Foreign tracked container intersects the retiring slot")
                    entry = actual.get(sid)
                    if entry is None and allow_retained and isinstance(info.native_container, NativeSlotContainer):
                        # Correlation only: canonical backend teardown must
                        # freshly prove the exact CID AND name already absent.
                        entry = actual[sid] = info.native_container
                    if entry is None or identity != entry.owner or info.container_id != entry.container_id or info.container_name != entry.container_name:
                        raise StorageHostUnqualified("Tracked owner container is missing exact native inventory proof")
        return actual

    def _retire_native_owner(self, scope):
        with retirement_scope(scope), removal_wait(self._shutdown_begun):
            self._retire_native_owner_in_scope(scope)

    def _retire_native_owner_in_scope(self, scope):
        try:
            self._native_retirement_check(scope)
            observed = self._backend._slot_containers(scope.reservation.slot_id)
            actual = self._native_retirement_known(scope, observed, allow_retained=True)
            for record in eligible_teardowns(scope):
                entry = NativeSlotContainer(
                    record.container_id, record.name, record.sandbox_id, (record.owner_id, record.thread_id), record.slots, record.daemon_id, False, False, record.created_at, record.network_mode, record.policy_digest, record.resources
                )
                current = actual.get(record.sandbox_id)
                if current is not None and (current.container_id, current.container_name, current.owner, current.slots, current.created_at, current.network_mode, current.policy_digest, current.resources) != (
                    entry.container_id,
                    entry.container_name,
                    entry.owner,
                    entry.slots,
                    entry.created_at,
                    entry.network_mode,
                    entry.policy_digest,
                    entry.resources,
                ):
                    raise StorageHostUnqualified("Native teardown record conflicts with current slot inventory")
                if current is None:
                    actual[record.sandbox_id] = entry
            self._native_retirement_check(scope)
            for sid, entry in sorted(actual.items()):
                scope.assert_current()
                info = SandboxInfo(sid, "", container_name=entry.container_name, container_id=entry.container_id, owner=entry.owner, chat_storage_enabled=True, native_container=entry, native_slots=entry.slots)
                self._retire_unheld_container(sid, info, entry.owner)
            self._prove_native_retirement_absent(scope)
        except Exception as exc:
            raise StorageHostUnqualified("Native containment is unconfirmed; preserve the backing") from exc

    def _prove_native_retirement_absent(self, scope):
        self._native_retirement_check(scope)
        observed = self._backend._slot_containers(scope.reservation.slot_id)
        self._native_retirement_known(scope, observed)
        if observed:
            raise StorageHostUnqualified("Native slot containers remain; absence is unconfirmed")
        if eligible_teardowns(scope):
            raise StorageHostUnqualified("Native slot retains an unresolved original resource set")
        self._native_retirement_check(scope)

    @contextlib.contextmanager
    def _candidate_owner_scope(self, info):
        if not self._managed_pool_required():
            yield
            return
        if info.owner is None:
            raise StorageHostUnqualified("Native lifecycle candidate has no opaque owner")
        with self._owner_admission_scope(info.owner[0]):
            self._assert_managed_container(info)
            yield

    def _begin_native_creation_call(self, sandbox_id):
        if not isinstance(getattr(self, "_native_creation", None), NativeCreateBridge):
            return None
        with self._lock:
            reservations = getattr(self, "_native_start_reservations", None)
            if reservations is None:
                reservations = self._native_start_reservations = {}
            if sandbox_id not in self._starting or sandbox_id in reservations:
                raise StorageHostUnqualified("Native creation must own one exact worker starting reservation")
            token = object()
            reservations[sandbox_id] = token
            return token

    def _finish_native_creation_call(self, sandbox_id, reservation):
        """Retain an unreturned verified result before its starting mark clears."""
        bridge = getattr(self, "_native_creation", None)
        if reservation is None or not isinstance(bridge, NativeCreateBridge):
            return

        def transfer_if_counted(handoff):
            with self._lock:
                active = self._sandbox_infos.get(sandbox_id)
                parked = self._warm_pool.get(sandbox_id)
                warm = parked[0] if parked is not None else None
                if any(info is not None and info.container_id == handoff.verified.container_id for info in (active, warm)):
                    bridge.handoffs.transferred_locked(handoff)
                    return True
            return False

        for handoff in bridge.handoffs.for_reservation(sandbox_id, reservation):
            if handoff.verified is None or transfer_if_counted(handoff):
                continue
            actual = handoff.verified
            info = SandboxInfo(sandbox_id, "", container_name=actual.name, container_id=actual.container_id, provenance=PROVENANCE_CREATED, owner=(actual.owner_id, actual.thread_id), chat_storage_enabled=True, native_slots=actual.slots)
            try:
                # This is actual inspected identity, with no fabricated client
                # or endpoint. Canonical fenced cleanup retries from quarantine.
                self._quarantine_after_failed_destroy(sandbox_id, info, DestroyOutcome.UNKNOWN, identity=info.owner)
            except Exception:
                logger.warning("Native creation handoff could not enter quarantine for %s; identity and capacity retained", sandbox_id, exc_info=True)
            transfer_if_counted(handoff)

    def _assert_managed_publication(self, info, *, bootstrap=None):
        """Memory-only check safe inside provider/lease metadata locks."""
        if bootstrap is None:
            self._require_runtime_admission()
        else:
            self._require_bootstrap_accounting_locked(bootstrap)
        if not getattr(self, "_managed_runtime_required", False):
            return
        host_owner = getattr(getattr(self, "_chat_storage_host", None), "pool_runtime_owner", None)
        if (host_owner is not None and host_owner.closing) or not (self._pool_runtime_current() or getattr(info, "mountless_provider", None) is self):
            raise StorageHostUnqualified("Managed chat client lacks its live runtime ownership")
        gate = getattr(self, "_owner_admissions", None)
        if isinstance(self._backend, LocalContainerBackend) and getattr(info, "mountless_provider", None) is not self and (info.owner is None or info.native_slots is None):
            raise StorageHostUnqualified("Native publication has no fresh actual owner and slot facts")
        if gate is not None and info.owner is not None and not gate.allowed_locked(info.owner[0], info.native_slots or ()):
            raise StorageHostUnqualified("Native publication intersects a live owner or slot retirement")
        bridge = getattr(self, "_native_creation", None)
        if isinstance(bridge, NativeCreateBridge) and bridge.teardowns.blocks_locked(owner_id=info.owner[0] if info.owner is not None else None, name=info.container_name, container_id=info.container_id, slots=info.native_slots or ()):
            raise StorageHostUnqualified("Native publication intersects unresolved teardown evidence")

    def _assert_managed_container(self, info, *, teardown=False):
        if not self._managed_pool_required():
            return
        if getattr(info, "mountless_provider", None) is self:
            if not teardown:
                self._assert_managed_publication(info)
            return
        owner = getattr(self, "_pool_runtime_owner", None)
        if owner is None:
            raise StorageHostUnqualified("Unqualified runtime cannot adopt or remove a managed container")
        owner.assert_provider(self, teardown=teardown)
        bridge = getattr(self, "_native_creation", None)
        if not isinstance(bridge, NativeCreateBridge):
            raise StorageHostUnqualified("Native container lacks its installed creation evidence")
        with self._lock:
            active = self._sandbox_infos.get(info.sandbox_id)
            parked = self._warm_pool.get(info.sandbox_id)
            known_live = active is info or (parked is not None and parked[0] is info)
        bridge.assert_candidate_current(info, teardown=teardown, known_live=known_live)
        if not teardown and isinstance(self._backend, LocalContainerBackend):
            if info.owner is None:
                raise StorageHostUnqualified("Native candidate has no actual owner attribution")
            with self._owner_admission_scope(info.owner[0]) as reference:
                actual = self._backend._native_candidate_container(info)
                self._owner_admission_gate().register_slots(reference, actual.slots)
                with self._lock:
                    info.native_slots = actual.slots
                    if actual.network_mode == "open":
                        info.native_container = actual
                bridge.assert_candidate_current(info, known_live=known_live)

    def _assert_chat_runtime(self, paths):
        if not self._managed_pool_required():
            return
        from deerflow.spaces.chat_paths import ChatStoragePaths

        host_owner = getattr(self._storage_host(), "pool_runtime_owner", None)
        if host_owner is not None and host_owner.closing:
            raise StorageHostUnqualified("Managed storage runtime is closing")
        if not isinstance(paths, ChatStoragePaths) or paths.has_personal_files:
            owner = getattr(self, "_pool_runtime_owner", None)
            if owner is None:
                raise StorageHostUnqualified("Native chat storage requires its qualified provider")
            owner.assert_provider(self)
            bridge = getattr(self, "_native_creation", None)
            if not isinstance(bridge, NativeCreateBridge):
                raise StorageHostUnqualified("Native chat storage requires its completely installed creation evidence")
            bridge.assert_current()

    @property
    def requires_chat_storage_validation(self):
        return isinstance(getattr(self, "_backend", None), RemoteSandboxBackend) or self.requires_managed_chat_storage_validation

    @property
    def requires_managed_chat_storage_validation(self):
        from deerflow.config.app_config import peek_loaded_app_config
        from deerflow.spaces.chat_paths import ChatStoragePaths

        config = peek_loaded_app_config()
        return isinstance(get_paths(), ChatStoragePaths) or self._storage_host() is not None or getattr(getattr(config, "storage_spaces", None), "enabled", False) is True

    def _fresh_projection(self, prepared, thread_id, user_id):
        from deerflow.spaces.backings import BackingUnavailable
        from deerflow.spaces.chat_paths import ChatStoragePaths

        if prepared is None or not isinstance(prepared.paths, ChatStoragePaths) or (prepared.mounts.user_id, prepared.mounts.thread_id) != (user_id, thread_id):
            raise BackingUnavailable("Chat storage admission returned another scope")
        current = get_paths()
        if isinstance(current, ChatStoragePaths) and current.routing_signature() != prepared.paths.routing_signature():
            raise BackingUnavailable("Chat storage routing changed; start a new run")
        return prepared

    @contextlib.contextmanager
    def _chat_scope(self, thread_id, user_id):
        with self._owner_admission_scope(user_id):
            with self._chat_scope_in_owner(thread_id, user_id) as prepared:
                yield prepared

    @contextlib.contextmanager
    def _chat_scope_in_owner(self, thread_id, user_id):
        from deerflow_extension_api.storage import StorageUnsupported

        from deerflow.config.paths import paths_scope

        if not self.requires_managed_chat_storage_validation:
            yield None
            return
        host = self._storage_host()
        if host is None or thread_id is None:
            raise StorageUnsupported("Chat storage requires its live host and conversation identity")
        prepared = self._fresh_projection(host.prepare_sync(user_id, thread_id), thread_id, user_id)
        self._assert_chat_runtime(prepared.paths)
        prepared.paths.check_thread_capacity(thread_id, user_id=user_id)
        with paths_scope(prepared.paths):
            yield prepared

    @contextlib.asynccontextmanager
    async def _chat_scope_async(self, thread_id, user_id):
        with self._owner_admission_scope(user_id):
            async with self._chat_scope_async_in_owner(thread_id, user_id) as prepared:
                yield prepared

    @contextlib.asynccontextmanager
    async def _chat_scope_async_in_owner(self, thread_id, user_id):
        from deerflow_extension_api.storage import StorageUnsupported

        from deerflow.config.paths import paths_scope
        from deerflow.utils.file_io import await_drained, run_file_io

        if not self.requires_managed_chat_storage_validation:
            yield None
            return
        host = self._storage_host()
        if host is None or thread_id is None:
            raise StorageUnsupported("Chat storage requires its live host and conversation identity")
        prepared = self._fresh_projection(await await_drained(host.prepare_async(user_id, thread_id)), thread_id, user_id)
        await await_drained(run_sync_lifecycle_operation(self._assert_chat_runtime, prepared.paths))
        await await_drained(run_file_io(prepared.paths.check_thread_capacity, thread_id, user_id=user_id))
        with paths_scope(prepared.paths):
            yield prepared

    def _candidate_identity(self, sandbox_id, thread_id, user_id, allow_unscoped_borrow):
        from deerflow.spaces.backings import BackingUnavailable

        with self._lock:
            identity = self._active_sandbox_identity.get(sandbox_id)
            client, info = self._sandboxes.get(sandbox_id), self._sandbox_infos.get(sandbox_id)
        if client is None or info is None or identity is None or identity[0] != user_id or (not allow_unscoped_borrow and identity != (user_id, thread_id)):
            raise BackingUnavailable("Retained chat storage has no matching owner identity")
        return client, info, identity

    def _validate_chat_candidate(self, sandbox_id, prepared, snapshot):
        from deerflow.spaces.backings import BackingUnavailable

        client, info, identity = snapshot
        if not isinstance(self._backend, LocalContainerBackend):
            raise BackingUnavailable("Chat storage requires the qualified local Docker backend")
        prepared.mounts.validate_sources()
        try:
            container_id = self._backend.validate_thread_mounts(info, mounts=prepared.mounts, protected_roots=getattr(prepared, "protected_roots", ()))
            self._assert_managed_container(info)
        except ChatMountMismatch:
            raise
        except (BackingUnavailable, StorageHostUnqualified):
            if self._local_docker_recovery() and info.container_id:
                observed = self._inspect_local_recovery(info)
                if observed is None or observed.container_id != info.container_id or observed.runtime_running is False:
                    client.require_runtime_recovery()
                    raise SandboxClientUnavailableError(sandbox_id) from None
            raise
        with self._lock:
            if self._sandboxes.get(sandbox_id) is not client or self._sandbox_infos.get(sandbox_id) is not info or self._active_sandbox_identity.get(sandbox_id) != identity:
                raise BackingUnavailable("Chat client incarnation changed during inspection")
            if info.container_id is None:
                info.container_id = container_id
            if info.container_id != container_id:
                raise BackingUnavailable("Chat container incarnation changed during inspection")
        return _ChatCandidate(self, sandbox_id, client, info, container_id, identity)

    def _recheck_remote_thread_data(self, thread_id: str, info: SandboxInfo, *, user_id: str) -> str | None:
        epoch = self._acquire_epoch_of(info.sandbox_id)
        try:
            return self._backend.require_thread_data_directory(thread_id, info, user_id=user_id, refresh=True)
        except RemoteSandboxIncarnationGone:
            self._forget_lost_sandbox(info.sandbox_id, expected_epoch=epoch, gone_info=info)
            return None
        except RemoteSandboxRuntimeEnded:
            self._drop_unhealthy_sandbox(info.sandbox_id, "its Pod has ended", expected_info=info)
            return None

    def _local_docker_recovery(self) -> bool:
        backend = getattr(self, "_backend", None)
        return isinstance(backend, LocalContainerBackend) and getattr(backend, "_runtime", None) == "docker"

    # All backends can reuse a logical ID when replacing a parked client.
    # Bind and release by client identity even without local Docker recovery.
    requires_instance_bound_leases = True

    def _local_recovery_required(self, client) -> bool:
        return self._local_docker_recovery() and getattr(client, "runtime_recovery_required", False) is True

    def _inspect_local_recovery(self, info: SandboxInfo | None) -> SandboxInfo | None:
        if info is None or not info.container_id:
            raise SandboxRecoveryDeferredError("The previous sandbox identity is unavailable. Retry after the sandbox runtime can be verified.")
        try:
            observed = self._backend.inspect_runtime(info.sandbox_id)
        except Exception as error:
            raise SandboxRecoveryDeferredError("The sandbox runtime could not be verified. Retry after Docker is reachable.") from error
        if observed is not None and (observed.sandbox_id != info.sandbox_id or not observed.container_id):
            raise SandboxRecoveryDeferredError("Docker did not confirm the sandbox identity. Retry after the runtime can be verified.")
        return observed

    def _assert_local_recovery_teardown(self, info: SandboxInfo | None) -> None:
        observed = self._inspect_local_recovery(info)
        if observed is not None and observed.container_id != info.container_id:
            raise SandboxRecoveryDeferredError("A different sandbox occupies the old runtime name. Retry after its ownership and storage have been verified.")
        if self._backend._network_mode == "open":
            return
        if not self._managed_pool_required():
            raise SandboxRecoveryDeferredError("The previous sandbox's network resources could not be verified. Ask a Docker operator to reconcile the exact container and paired resources before retrying.")
        if observed is None:
            bridge = getattr(self, "_native_creation", None)
            records = bridge.teardowns.records() if isinstance(bridge, NativeCreateBridge) else ()
            if not any((record.sandbox_id, record.container_id, record.name, (record.owner_id, record.thread_id)) == (info.sandbox_id, info.container_id, info.container_name, info.owner) for record in records):
                raise SandboxRecoveryDeferredError(
                    "The old sandbox container is absent and its paired Docker resources remain reserved without a complete teardown record. "
                    "Ask a Docker operator to inspect the retained resources and reconcile them through the Gateway startup storage checks before retrying."
                )

    def _retire_missing_local_warm_entry(self, info: SandboxInfo) -> bool:
        observed = self._inspect_local_recovery(info)
        if observed is not None:
            if observed.container_id != info.container_id:
                raise SandboxRecoveryDeferredError("A different sandbox occupies the old runtime name. Retry after its ownership and storage have been verified.")
            if observed.runtime_running is not False:
                return False
        info.runtime_recovery_required = True
        sandbox_id = info.sandbox_id
        with get_sandbox_lease_manager(self).reserve_idle_teardown(sandbox_id) as reserved:
            if not reserved or not self._destroy_warm_entry(sandbox_id, info, reason="runtime recovery", still_reapable=lambda: True):
                raise SandboxRecoveryDeferredError("The previous sandbox could not be retired safely. Retry after its cleanup is confirmed.")
        return True

    def _recover_local_client(self, client, info: SandboxInfo | None) -> bool:
        """Return whether this exact client can be used again after fresh proof."""
        observed = self._inspect_local_recovery(info)
        sandbox_id = info.sandbox_id
        with get_sandbox_lease_manager(self).reserve_idle_teardown(sandbox_id) as reserved:
            if not reserved:
                raise SandboxRecoveryDeferredError("The previous sandbox is still in use. Retry after its remaining operations finish.")
            with self._lock:
                if self._sandboxes.get(sandbox_id) is not client or self._sandbox_infos.get(sandbox_id) is not info:
                    return False
            if observed is not None and observed.container_id != info.container_id:
                raise SandboxRecoveryDeferredError("A different sandbox occupies the old runtime name. Retry after its ownership and storage have been verified.")
            if observed is None or observed.runtime_running is False or client.requires_container_recycle:
                info.runtime_recovery_required = True
                try:
                    retired = self._destroy_tracked(sandbox_id, still_reapable=lambda: self._sandboxes.get(sandbox_id) is client and self._sandbox_infos.get(sandbox_id) is info)
                except SandboxCleanupIncompleteError as error:
                    raise SandboxRecoveryDeferredError("Docker could not confirm cleanup of the previous sandbox. Ask an operator to inspect the retained Docker resources before retrying.") from error
                if not retired:
                    raise SandboxRecoveryDeferredError("The previous sandbox could not be retired safely. Retry after its cleanup is confirmed.")
                return False
            ready = self._backend.discover(sandbox_id)
            if ready is None or ready.requires_replacement or ready.container_id != info.container_id or ready.sandbox_url != info.sandbox_url or ready.request_headers != info.request_headers:
                raise SandboxRecoveryDeferredError("The previous sandbox endpoint could not be verified. Retry after the sandbox is ready.")
            final = self._inspect_local_recovery(info)
            if final is None or final.container_id != info.container_id or final.runtime_running is not True:
                raise SandboxRecoveryDeferredError("The sandbox changed during recovery. Retry to verify its current runtime.")
            with self._lock:
                if self._sandboxes.get(sandbox_id) is not client or self._sandbox_infos.get(sandbox_id) is not info:
                    return False
                client.confirm_runtime_recovery()
            return True

    def _validate_remote_chat_candidate(self, sandbox_id, snapshot):
        from deerflow.spaces.backings import BackingUnavailable

        client, info, identity = snapshot
        user_id, thread_id = identity
        container_id = self._recheck_remote_thread_data(thread_id, info, user_id=user_id)
        if container_id is None:
            raise SandboxClientUnavailableError(sandbox_id)
        token = _ChatCandidate(self, sandbox_id, client, info, container_id, identity)
        if not self.storage_candidate_is_current(token):
            raise BackingUnavailable("Remote sandbox client changed after storage admission")
        return token

    def storage_candidate_is_current(self, candidate):
        if candidate is None:
            return not self.requires_chat_storage_validation
        if not isinstance(candidate, _ChatCandidate) or candidate.provider is not self:
            return False
        with self._lock:
            try:
                self._assert_managed_publication(candidate.info)
            except StorageHostUnqualified:
                return False
            return (
                candidate.sandbox_id not in getattr(self, "_cleanup_pending", {})
                and not self._local_recovery_required(candidate.client)
                and self._sandboxes.get(candidate.sandbox_id) is candidate.client
                and self._sandbox_infos.get(candidate.sandbox_id) is candidate.info
                and candidate.info.container_id == candidate.container_id
                and self._active_sandbox_identity.get(candidate.sandbox_id) == candidate.identity
            )

    def validate_storage_candidate(self, sandbox_id, *, thread_id, user_id, allow_unscoped_borrow=False):
        if not self.requires_chat_storage_validation:
            return None
        snapshot = self._candidate_identity(sandbox_id, thread_id, user_id, allow_unscoped_borrow)
        if isinstance(self._backend, RemoteSandboxBackend) and not self.requires_managed_chat_storage_validation:
            return self._validate_remote_chat_candidate(sandbox_id, snapshot)
        identity = snapshot[2]
        with self._chat_scope(identity[1], identity[0]) as prepared:
            token = self._validate_chat_candidate(sandbox_id, prepared, snapshot)
            self._fresh_projection(self._storage_host().prepare_sync(identity[0], identity[1]), identity[1], identity[0])
            if not self.storage_candidate_is_current(token):
                from deerflow.spaces.backings import BackingUnavailable

                raise BackingUnavailable("Chat client changed after admission")
            return token

    async def validate_storage_candidate_async(self, sandbox_id, *, thread_id, user_id, allow_unscoped_borrow=False):
        from deerflow.utils.file_io import await_drained, run_file_io

        if not self.requires_chat_storage_validation:
            return None
        snapshot = self._candidate_identity(sandbox_id, thread_id, user_id, allow_unscoped_borrow)
        if isinstance(self._backend, RemoteSandboxBackend) and not self.requires_managed_chat_storage_validation:
            return await run_sync_lifecycle_operation(self._validate_remote_chat_candidate, sandbox_id, snapshot)
        identity = snapshot[2]
        async with self._chat_scope_async(identity[1], identity[0]) as prepared:
            token = await await_drained(run_file_io(self._validate_chat_candidate, sandbox_id, prepared, snapshot))
            self._fresh_projection(await self._storage_host().prepare_async(identity[0], identity[1]), identity[1], identity[0])
            if not self.storage_candidate_is_current(token):
                from deerflow.spaces.backings import BackingUnavailable

                raise BackingUnavailable("Chat client changed after admission")
            return token

    def _raise_if_shutting_down(self) -> None:
        """Refuse admission once shutdown began; safe with or without ``_lock`` held."""
        if not getattr(self, "_admission_closed", False):
            return
        raise SandboxCapacityExceededError(
            "Sandbox provider is shutting down; cannot acquire sandbox",
            active=len(self._sandboxes),
            warm=len(self._warm_pool),
            replicas=int(self._config.get("replicas", DEFAULT_REPLICAS)),
            retry_after_seconds=30.0,
            reason="shutdown",
        )

    @_owned_acquisition
    def acquire(self, thread_id: str | None = None, *, user_id: str | None = None) -> str:
        """Acquire a sandbox environment and return its ID.

        For the same thread_id, this method will return the same sandbox_id
        across multiple turns, multiple processes, and (with shared storage)
        multiple pods.

        Thread-safe with both in-process and cross-process locking.

        Args:
            thread_id: Optional thread ID for thread-specific configurations.

        Returns:
            The ID of the acquired sandbox environment.
        """
        self._require_runtime_admission()
        self._raise_if_shutting_down()
        effective_user_id = self._effective_acquire_user_id(user_id)
        with self._chat_scope(thread_id, effective_user_id):
            if thread_id:
                with self._acquire_serializer.hold(self._thread_key(thread_id, effective_user_id)):
                    for attempt in range(2):
                        with self._lock:
                            previous = dict(self._sandboxes)
                        result = self._acquire_internal(thread_id, user_id=effective_user_id)
                        if self.requires_managed_chat_storage_validation:
                            try:
                                self.validate_storage_candidate(result, thread_id=thread_id, user_id=effective_user_id)
                            except BaseException as exc:
                                self._rollback_chat_admission(result, previous)
                                if isinstance(exc, ChatMountMismatch) and attempt == 0:
                                    self._assert_chat_cleanup_absent(result)
                                    continue
                                raise
                        break
            else:
                result = self._acquire_internal(thread_id, user_id=effective_user_id)
            with self._lock:
                self._require_runtime_admission()
            return result

    def _retire_chat_candidate(self, sandbox_id, client, info):
        from deerflow.spaces.backings import BackingUnavailable

        if client is None or info is None or not info.container_id:
            raise BackingUnavailable("The previous chat client identity is unknown")
        self._assert_managed_container(info, teardown=True)

        def cleanup():
            with self._lock:
                if self._sandboxes.get(sandbox_id) is not client or self._sandbox_infos.get(sandbox_id) is not info:
                    raise BackingUnavailable("Chat client changed before replacement")
                self._mark_cleanup_pending_locked(sandbox_id, DestroyOutcome.UNKNOWN)
            self._destroy_tracked(sandbox_id, still_reapable=lambda: self._sandboxes.get(sandbox_id) is client and self._sandbox_infos.get(sandbox_id) is info)

        if not cleanup_unheld_sandbox(self, sandbox_id, cleanup, defer_release=False):
            raise BackingUnavailable("The previous chat client is still held by another execution")
        self._assert_chat_cleanup_absent(sandbox_id)

    @contextlib.asynccontextmanager
    async def conversation_cleanup_scope(self, paths, thread_id, *, user_id, helpers=False):
        """Fence creation and host writes through physical/logical deletion.

        This is a host lifecycle capability, not ordinary file admission. The
        caller already holds the exact thread's durable delete reservation and
        refreshes its resource incarnation after teardown before removing files.
        Without native storage ``paths`` is ``None`` and there is no such gate.
        With ``helpers`` the containers of its helpers with their own skills end too.
        """
        from deerflow.spaces.backings import BackingUnavailable
        from deerflow.spaces.chat_gate import conversation_gate

        if not isinstance(self._backend, LocalContainerBackend) or self._backend._runtime != "docker":
            raise BackingUnavailable("Conversation cleanup requires strict local Docker inventory")
        key = self._thread_key(thread_id, user_id)
        async with self._acquire_serializer.hold_async(key):
            async with conversation_gate(paths, thread_id, user_id=user_id) if paths is not None else contextlib.nullcontext():
                await run_sync_lifecycle_operation(self._retire_conversation_containers, key, helpers)
                yield

    def _retire_conversation_containers(self, key, helpers=False):
        from deerflow.spaces.backings import BackingUnavailable

        def observe():
            running = self._backend.list_running(strict=True)
            if helpers and any(info.owner is not None and info.owner[0] == key[0] and info.conversation is None and is_skill_sandbox_scope(info.owner[1]) for info in running):
                raise BackingUnavailable("A helper's container does not say which conversation it belongs to")
            return {info.sandbox_id: info for info in running if info.owner == key or (helpers and info.conversation == key)}

        observed = observe()
        with self._lock:
            # A scope of this process still says its conversation; of an adopted container only the backend does.
            identities = {sid: owner for sid, owner in (*self._active_sandbox_identity.items(), *self._warm_pool_identity.items()) if owner == key or (helpers and owner is not None and (owner[0], sandbox_data_thread_id(owner[1])) == key)}
        identities |= {sid: info.owner for sid, info in observed.items()}
        for sandbox_id in sorted(identities):
            actual = observed.get(sandbox_id)
            if actual is not None:
                self._assert_managed_container(actual, teardown=True)

            self._retire_unheld_container(sandbox_id, actual, identities[sandbox_id])
        if observe():
            raise BackingUnavailable("Conversation container absence is not confirmed")

    def stop_for_user(self, user_id: str) -> int | None:
        """Stop this person's containers on this Docker host, found by their owner label.

        One that another Gateway process owns, or that a run still uses, is
        left and counted. Remote sandboxes and Apple containers carry no
        label that can be asked for here. The container of a synth carries no
        person's either: ``account_work`` counts those of a private one by its files.
        """
        if not isinstance(self._backend, LocalContainerBackend) or self._backend.runtime != "docker":
            return super().stop_for_user(user_id)

        def running():
            return {info.sandbox_id: info for info in self._backend.list_running(strict=True) if info.owner is not None and info.owner[0] == user_id}

        observed = running()
        with self._lock:
            known = {sandbox_id: owner for sandbox_id, owner in (*self._active_sandbox_identity.items(), *self._warm_pool_identity.items()) if owner is not None and owner[0] == user_id}
        for sandbox_id in sorted(known.keys() | observed.keys()):
            actual = observed.get(sandbox_id)
            try:
                if actual is not None:
                    self._assert_managed_container(actual, teardown=True)
                with removal_wait(self._shutdown_begun):
                    self._retire_unheld_container(sandbox_id, actual, actual.owner if actual is not None else known[sandbox_id])
            except Exception as error:  # noqa: BLE001 - one that stays must not keep the others from ending; it is counted below
                logger.info("Sandbox %s of an account that is off is not stopped yet: %s", sandbox_id, error)
        return len(running())

    def _retire_unheld_container(self, sandbox_id, actual, key, *, _expected_teardown=None):
        """One canonical holder/local/store-fenced path for inspected identity."""
        from deerflow.spaces.backings import BackingUnavailable

        def cleanup():
            if _expected_teardown is not None:
                bridge = getattr(self, "_native_creation", None)
                if bridge is None:
                    raise BackingUnavailable("Native cleanup lost its owning evidence bridge")
                bridge.assert_current(teardown=True)
                if _expected_teardown not in bridge.teardowns.records():
                    return
            with self._lock:
                warm = self._warm_pool.get(sandbox_id)
                current = self._sandbox_infos.get(sandbox_id) or (warm[0] if warm is not None else None)
                identity = self._active_sandbox_identity.get(sandbox_id) or self._warm_pool_identity.get(sandbox_id)
            if current is None:
                if actual is None:
                    return
                if not self._claim_ownership(sandbox_id, for_destroy=True):
                    raise BackingUnavailable("Conversation container belongs to another Gateway")
                with self._lock:
                    if sandbox_id in self._sandbox_infos or sandbox_id in self._warm_pool or sandbox_id in self._starting:
                        raise BackingUnavailable("Conversation container changed during cleanup")
                    self._warm_pool[sandbox_id] = (actual, time.monotonic())
                    self._warm_pool_identity[sandbox_id] = key
                    current, identity = actual, key
            if identity != key or not current.container_id or (actual is not None and current.container_id != actual.container_id):
                raise BackingUnavailable("Conversation container incarnation is unknown or changed")
            with self._lock:
                if actual is not None and isinstance(actual.native_container, NativeSlotContainer):
                    if current.container_name != actual.container_name or (current.owner is not None and current.owner != key):
                        raise BackingUnavailable("Native cleanup correlation changed before reservation")
                    current.native_container, current.native_slots, current.owner = actual.native_container, actual.native_slots, key
                self._mark_cleanup_pending_locked(sandbox_id, DestroyOutcome.UNKNOWN)
            self._destroy_tracked(sandbox_id, still_reapable=lambda: self._sandbox_infos.get(sandbox_id) is current or self._warm_pool.get(sandbox_id, (None, 0.0))[0] is current)

        try:
            if not cleanup_unheld_sandbox(self, sandbox_id, cleanup, defer_release=False):
                raise BackingUnavailable("Conversation container is retained by another execution")
        finally:
            self._hand_on_unfinished_cleanup(sandbox_id)
        self._assert_chat_cleanup_absent(sandbox_id)

    def _assert_chat_cleanup_absent(self, sandbox_id):
        from deerflow.spaces.backings import BackingUnavailable

        with self._lock:
            if sandbox_id in self._sandboxes or sandbox_id in self._sandbox_infos or sandbox_id in self._warm_pool or sandbox_id in self._starting:
                raise BackingUnavailable("Previous chat mount cleanup is not confirmed")

    def _rollback_chat_admission(self, sandbox_id, previous):
        """Drain a newly admitted client without destroying a borrowed holder."""
        with self._lock:
            client = self._sandboxes.get(sandbox_id)
            if client is None or previous.get(sandbox_id) is client:
                return
            self._mark_cleanup_pending_locked(sandbox_id, DestroyOutcome.UNKNOWN)
        try:
            cleanup_unheld_sandbox(
                self,
                sandbox_id,
                lambda: self._destroy_tracked(
                    sandbox_id,
                    still_reapable=lambda: self._sandboxes.get(sandbox_id) is client,
                ),
                expected_client=client,
            )
        except Exception:
            # The existing destroy path retains failed teardown in the warm
            # quarantine and counts it against replicas until absence is known.
            logger.warning("Failed chat admission cleanup remains pending for %s", sandbox_id, exc_info=True)

    # ── Prewarm: the first turn's container, built while the person types ──

    def _prewarm_claim_timeout(self) -> float:
        configured = self._config.get("prewarm_claim_timeout")
        return float(DEFAULT_PREWARM_CLAIM_TIMEOUT if configured is None else configured)

    # The mark is the parked ``SandboxInfo`` *object*, never the id: ids are
    # deterministic per (user, thread) and reused, so a container replaced or
    # evicted and later rebuilt and parked under the same id would otherwise
    # inherit an ancient mark and be stopped as "unclaimed". A rebuilt
    # container is a new object; only a claim re-parks the same one, and the
    # claim pops the mark. The pool's own release timestamp is the clock.

    def _mark_prewarm_unclaimed_locked(self, sandbox_id: str, info: SandboxInfo) -> None:
        marks = getattr(self, "_prewarmed_unclaimed", None)
        if marks is None:
            marks = self._prewarmed_unclaimed = {}
        marks[sandbox_id] = info

    def _forget_prewarm_unclaimed_locked(self, sandbox_id: str) -> None:
        marks = getattr(self, "_prewarmed_unclaimed", None)
        if marks is not None:
            marks.pop(sandbox_id, None)

    def _is_unclaimed_prewarm_locked(self, sandbox_id: str, parked: SandboxInfo) -> bool:
        marks = getattr(self, "_prewarmed_unclaimed", None)
        return marks is not None and marks.get(sandbox_id) is parked

    async def prewarm_async(self, thread_id: str, *, user_id: str | None = None) -> str | None:
        """Build and park ``thread_id``'s sandbox without blocking the event loop."""
        self._require_runtime_admission()
        effective_user_id = self._effective_acquire_user_id(user_id)
        async with self._chat_scope_async(thread_id, effective_user_id):
            admitted = self._submit_prewarm(thread_id, user_id=effective_user_id)
        if admitted is None:
            return None
        worker, stop = admitted
        wrapped = asyncio.wrap_future(worker)
        try:
            result = await asyncio.shield(wrapped)
            with self._lock:
                self._require_runtime_admission()
            return result
        except asyncio.CancelledError:
            stop.set()
            worker.cancel()
            # Keep the caller attached until creation/cleanup has settled,
            # even if shutdown or repeated Stop requests cancel it again.
            while not wrapped.done():
                try:
                    await asyncio.shield(wrapped)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            if not wrapped.cancelled():
                wrapped.exception()
            raise

    def prewarm(self, thread_id: str, *, user_id: str | None = None) -> str | None:
        """Run one admitted speculative build, or skip it immediately if busy."""
        self._require_runtime_admission()
        effective_user_id = self._effective_acquire_user_id(user_id)
        with self._chat_scope(thread_id, effective_user_id):
            admitted = self._submit_prewarm(thread_id, user_id=effective_user_id)
            result = admitted[0].result() if admitted is not None else None
            with self._lock:
                self._require_runtime_admission()
            return result

    def _submit_prewarm(self, thread_id: str, *, user_id: str | None) -> tuple[Future[str | None], threading.Event] | None:
        self._require_runtime_admission()
        effective_user_id = self._effective_acquire_user_id(user_id)
        gate = self._owner_admission_gate() if self._managed_pool_required() else None
        reference = gate.enter(effective_user_id, borrow=OWNER_ADMISSION.get()) if gate is not None else None
        admitted = None
        try:
            with self._lock:
                self._require_runtime_admission()
                future = getattr(self, "_prewarm_future", None)
                if not (self._shutdown_called or getattr(self, "_prewarm_closed", False) or (future is not None and not future.done())):
                    executor = getattr(self, "_prewarm_executor", None)
                    if executor is None:
                        executor = self._prewarm_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aio-sandbox-prewarm")
                    stop = self._prewarm_stop = threading.Event()
                    context = contextvars.copy_context()
                    context.run(_ACQUISITION_CANCELLED.set, stop)
                    if reference is not None:
                        context.run(OWNER_ADMISSION.set, reference)
                    future = self._prewarm_future = executor.submit(context.run, self._prewarm, thread_id, user_id=effective_user_id)
                    admitted = (future, stop)
            if admitted is None:
                if reference is not None:
                    gate.end(reference)
                return None
            # Already-complete futures invoke this immediately; never register
            # it under the provider lock. This reference spans actual completion.
            if reference is not None:
                admitted[0].add_done_callback(lambda _future: gate.end(reference))
            return admitted
        except BaseException:
            if reference is not None:
                gate.end(reference)
            raise

    def _stop_prewarm_worker(self) -> None:
        # Admission may be waiting for the host loop. The lifecycle guard keeps
        # this join on a worker while the owning loop continues to serve it.
        with self._lock:
            self._prewarm_closed = True
            stop = getattr(self, "_prewarm_stop", None)
            if stop is not None:
                stop.set()
            executor = getattr(self, "_prewarm_executor", None)
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=True)

    def _prewarm(self, thread_id: str, *, user_id: str) -> str | None:
        with self._chat_scope(thread_id, user_id):
            return self._prewarm_in_scope(thread_id, user_id=user_id)

    def _prewarm_in_scope(self, thread_id: str, *, user_id: str) -> str | None:
        """Build and park the container ``thread_id``'s first turn would build.

        The container a turn acquires is named by ``(user, thread)`` and shaped
        by nothing the person is about to type, so it can be built when the
        conversation is opened. It is created exactly as an acquisition
        creates it and then released, which parks it in the warm pool; the
        first turn finds it through the ordinary warm reclaim.

        Answers ``None`` rather than building when the thread already holds a
        sandbox, one is already parked or running under its name, or no slot
        is free. A prewarm never evicts and never waits: it is a guess, and a
        guess must not cost a real turn its container. One that no turn claims
        within ``prewarm_claim_timeout`` is stopped by the reaper below.
        """
        effective_user_id = self._effective_acquire_user_id(user_id)
        key = self._thread_key(thread_id, effective_user_id)
        with self._acquire_serializer.try_hold(key) as held:
            if not held or _acquisition_cancelled():
                return None
            self._ensure_skills_projection(effective_user_id)
            sandbox_id = self._sandbox_id_for_thread(thread_id, effective_user_id)
            with self._lock:
                if self._thread_sandboxes.get(key) is not None or sandbox_id in self._warm_pool:
                    return None
            paths = get_paths()
            lock_path = self._thread_lock_path(paths, thread_id, sandbox_id, user_id=effective_user_id)
            # The same cross-process lock an acquisition takes, so a turn
            # arriving in another worker serializes with this build instead of
            # colliding with it on the container name.
            with open(lock_path, "a", encoding="utf-8") as lock_file:
                locked = False
                try:
                    locked = _try_lock_file_exclusive(lock_file)
                    if not locked:
                        return None
                    if self._backend.discover(sandbox_id) is not None:
                        # Already running, started by another worker or left by
                        # an earlier process. The turn's own discovery decides
                        # what to do with it.
                        return None
                    try:
                        with self._lock:
                            previous = dict(self._sandboxes)
                        created = self._create_sandbox(thread_id, sandbox_id, user_id=effective_user_id, allow_eviction=False)
                        if self.requires_managed_chat_storage_validation:
                            try:
                                self.validate_storage_candidate(created, thread_id=thread_id, user_id=effective_user_id)
                            except BaseException:
                                self._rollback_chat_admission(created, previous)
                                raise
                    except SandboxSlotsBusyError:
                        logger.info("Not prewarming a sandbox for thread %s: every slot is taken", thread_id)
                        return None
                    except _AcquisitionCancelledError:
                        return None
                finally:
                    if locked:
                        _unlock_file(lock_file)
            # Park it. From here on the container is indistinguishable from one
            # a turn left behind, except for the claim clock.
            self.release(created)
            with self._lock:
                parked = self._warm_pool.get(created)
                if parked is not None:
                    self._mark_prewarm_unclaimed_locked(created, parked[0])
            if _acquisition_cancelled():
                if parked is not None and getattr(parked[0], "provenance", "unknown") == PROVENANCE_CREATED:
                    self._destroy_warm_entry(created, parked[0], reason="cancelled prewarm", still_reapable=lambda: self._is_unclaimed_prewarm_locked(created, parked[0]))
                else:
                    # A create may have rediscovered a pre-existing container.
                    # Park it normally; cancellation cannot make it our creation.
                    with self._lock:
                        self._forget_prewarm_unclaimed_locked(created)
                return None
        logger.info("Prewarmed sandbox %s for thread %s", created, thread_id)
        with self._lock:
            self._require_runtime_admission()
        return created

    #: How often the prewarm reaper looks; short against the claim timeout so
    #: an abandoned slot is returned close to when it was promised.
    PREWARM_CHECK_INTERVAL = 30.0

    def _start_prewarm_reaper(self) -> None:
        """Start the thread that enforces the claim timeout, if there is one.

        Its own thread, not the idle checker's: that one starts only for
        ``idle_timeout > 0``, and a deployment that keeps warm sandboxes
        until shutdown still needs an abandoned prewarm to give its slot back.
        """
        if self._prewarm_claim_timeout() <= 0:
            return
        if getattr(self, "_prewarm_reaper_thread", None) is not None and self._prewarm_reaper_thread.is_alive():
            return
        if getattr(self, "_prewarm_reaper_stop", None) is None:
            self._prewarm_reaper_stop = threading.Event()
        self._prewarm_reaper_stop.clear()
        self._prewarm_reaper_thread = threading.Thread(
            target=self._prewarm_reaper_loop,
            name="sandbox-prewarm-reaper",
            daemon=True,
        )
        self._prewarm_reaper_thread.start()
        logger.info("Started sandbox prewarm reaper thread (claim timeout: %.0fs)", self._prewarm_claim_timeout())

    def _stop_prewarm_reaper(self) -> None:
        # Read through ``getattr``: this runs from ``shutdown``, which must
        # stop every container it owns even when it is handed an instance
        # whose ``__init__`` never finished. Raising here would abandon the
        # stops that come after it -- the same reason the accepted-projection
        # bookkeeping above is read this way.
        stop = getattr(self, "_prewarm_reaper_stop", None)
        if stop is not None:
            stop.set()
        thread = getattr(self, "_prewarm_reaper_thread", None)
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=5)

    def _prewarm_reaper_loop(self) -> None:
        while not self._prewarm_reaper_stop.wait(self.PREWARM_CHECK_INTERVAL):
            try:
                with removal_rule(Background(self._shutdown_begun)):
                    self._reap_unclaimed_prewarms()
            except Exception:
                logger.exception("Error in sandbox prewarm reaper loop")

    def _reap_unclaimed_prewarms(self) -> None:
        """Stop prewarmed containers no turn claimed within the claim timeout.

        The parked object is the authority: a mark whose container is no
        longer the one parked under its id (claimed, evicted, replaced,
        destroyed, and possibly rebuilt since) is dropped without touching
        anything. Runs from the prewarm reaper thread, under the same fenced
        destroy as every other reap.
        """
        timeout = self._prewarm_claim_timeout()
        if timeout <= 0:
            return
        # Compared with warm-pool park timestamps, which are monotonic.
        now = time.monotonic()
        expired: list[tuple[str, SandboxInfo]] = []
        with self._lock:
            marks = getattr(self, "_prewarmed_unclaimed", None) or {}
            for sandbox_id, info in list(marks.items()):
                parked = self._warm_pool.get(sandbox_id)
                if parked is None or parked[0] is not info:
                    marks.pop(sandbox_id, None)
                    continue
                if now - parked[1] > timeout:
                    expired.append((sandbox_id, info))
        for sandbox_id, entry in expired:
            logger.info("Prewarmed sandbox %s was not claimed within %.0fs; stopping it", sandbox_id, timeout)
            stopped = self._destroy_warm_entry(
                sandbox_id,
                entry,
                reason="prewarm_unclaimed",
                still_reapable=lambda sid=sandbox_id, info=entry: self._warm_pool.get(sid, (None, 0.0))[0] is info and self._is_unclaimed_prewarm_locked(sid, info),
            )
            if stopped:
                with self._lock:
                    self._forget_prewarm_unclaimed_locked(sandbox_id)

    @_owned_acquisition
    async def acquire_async(self, thread_id: str | None = None, *, user_id: str | None = None) -> str:
        """Acquire a sandbox environment without blocking the event loop.

        Mirrors ``acquire()`` while keeping blocking backend operations off the
        event loop and using async-native readiness polling for newly created
        sandboxes.
        """
        self._require_runtime_admission()
        self._raise_if_shutting_down()
        effective_user_id = self._effective_acquire_user_id(user_id)
        async with self._chat_scope_async(thread_id, effective_user_id):
            if thread_id:
                async with self._acquire_serializer.hold_async(self._thread_key(thread_id, effective_user_id)):
                    for attempt in range(2):
                        with self._lock:
                            previous = dict(self._sandboxes)
                        result = await self._acquire_internal_async(thread_id, user_id=effective_user_id)
                        if self.requires_managed_chat_storage_validation:
                            try:
                                await self.validate_storage_candidate_async(result, thread_id=thread_id, user_id=effective_user_id)
                            except BaseException as exc:
                                await await_drained(run_sync_lifecycle_operation(self._rollback_chat_admission, result, previous))
                                if isinstance(exc, ChatMountMismatch) and attempt == 0:
                                    self._assert_chat_cleanup_absent(result)
                                    continue
                                raise
                        break
            else:
                result = await self._acquire_internal_async(thread_id, user_id=effective_user_id)
            with self._lock:
                self._require_runtime_admission()
            return result

    def _acquire_internal(self, thread_id: str | None, *, user_id: str) -> str:
        """Internal sandbox acquisition with two-layer consistency.

        Layer 1: In-process cache (fastest, covers same-process repeated access)
        Layer 2: Backend discovery (covers containers started by other processes;
                 sandbox_id is deterministic from thread_id so no shared state file
                 is needed — any process can derive the same container name)
        """
        # The serializer may have queued this caller before shutdown started.
        self._raise_if_shutting_down()
        self._ensure_skills_projection(user_id)
        cached_id = self._reuse_in_process_sandbox(thread_id, user_id=user_id)
        if cached_id is not None:
            return cached_id

        # Deterministic ID for thread-specific, random for anonymous
        sandbox_id = self._sandbox_id_for_thread(thread_id, user_id)
        if thread_id:
            key = self._thread_key(thread_id, user_id)
            with self._lock:
                self._assert_active_identity_available_locked(sandbox_id, key)

        # ── Layer 1.5: Warm pool (container still running, no cold-start) ──
        reclaimed_id = self._reclaim_warm_pool_sandbox(thread_id, sandbox_id, user_id=user_id)
        if reclaimed_id is not None:
            return reclaimed_id

        # ── Layer 2: Backend discovery + create (protected by cross-process lock) ──
        # Use a file lock so that two processes racing to create the same sandbox
        # for the same thread_id serialize here: the second process will discover
        # the container started by the first instead of hitting a name-conflict.
        if thread_id:
            return self._discover_or_create_with_lock(thread_id, sandbox_id, user_id=user_id)

        return self._create_sandbox(thread_id, sandbox_id, user_id=user_id)

    async def _acquire_internal_async(self, thread_id: str | None, *, user_id: str) -> str:
        """Async counterpart to ``_acquire_internal``."""
        self._raise_if_shutting_down()
        await run_sync_lifecycle_operation(self._ensure_skills_projection, user_id)
        cached_id = await _run_started_acquire_worker(
            self._acquire_worker_executor,
            self._reuse_in_process_sandbox,
            thread_id,
            user_id=user_id,
        )
        if cached_id is not None:
            return cached_id

        # Deterministic ID for thread-specific, random for anonymous. Deriving
        # it checks the thread's skills_view on disk through Paths.base_dir, so
        # it runs in a worker like the layers around it.
        sandbox_id = await _run_started_acquire_worker(
            self._acquire_worker_executor,
            self._sandbox_id_for_thread,
            thread_id,
            user_id,
        )
        if thread_id:
            key = self._thread_key(thread_id, user_id)
            with self._lock:
                self._assert_active_identity_available_locked(sandbox_id, key)

        # ── Layer 1.5: Warm pool (container still running, no cold-start) ──
        reclaimed_id = await _run_started_acquire_worker(
            self._acquire_worker_executor,
            self._reclaim_warm_pool_sandbox,
            thread_id,
            sandbox_id,
            user_id=user_id,
        )
        if reclaimed_id is not None:
            return reclaimed_id

        # ── Layer 2: Backend discovery + create (protected by cross-process lock) ──
        if thread_id:
            return await self._discover_or_create_with_lock_async(thread_id, sandbox_id, user_id=user_id)

        return await self._create_sandbox_async(thread_id, sandbox_id, user_id=user_id)

    def _discover_thread_sandbox(self, thread_id: str, sandbox_id: str, *, user_id: str) -> SandboxInfo | None:
        info = self._backend.discover(sandbox_id)
        if info is not None and isinstance(self._backend, RemoteSandboxBackend):
            self._backend.require_thread_data_directory(thread_id, info, user_id=user_id)
            if info.runtime_ended:
                info.requires_replacement = True
            elif info.runtime_running is not True:
                raise SandboxRecoveryDeferredError("The remote sandbox is not ready. Retry after its health is verified.")
        return info

    def _discover_or_create_with_lock(self, thread_id: str, sandbox_id: str, *, user_id: str | None = None) -> str:
        """Discover an existing sandbox or create a new one under a cross-process file lock.

        The file lock serializes concurrent sandbox creation for the same thread_id
        across multiple processes, preventing container-name conflicts.
        """
        paths = get_paths()
        effective_user_id = self._effective_acquire_user_id(user_id)
        lock_path = self._thread_lock_path(paths, thread_id, sandbox_id, user_id=effective_user_id)

        with open(lock_path, "a", encoding="utf-8") as lock_file:
            locked = False
            try:
                _lock_file_exclusive(lock_file)
                locked = True
                # Re-check in-process caches under the file lock in case another
                # thread in this process won the race while we were waiting.
                cached_id = self._recheck_cached_sandbox(thread_id, sandbox_id, user_id=effective_user_id)
                if cached_id is not None:
                    return cached_id

                # Backend discovery: another process may have created the container.
                discovered = self._discover_thread_sandbox(thread_id, sandbox_id, user_id=effective_user_id)
                if discovered is not None:
                    self._check_sandbox_reuse_policy(discovered, effective_user_id)
                    if discovered.requires_replacement:
                        if not self._replace_incompatible_sandbox(discovered, time.time()):
                            raise SandboxPolicyReplacementDeferredError(sandbox_id)
                    else:
                        return self._register_discovered_sandbox(thread_id, discovered, user_id=effective_user_id)

                return self._create_sandbox(thread_id, sandbox_id, user_id=effective_user_id)
            finally:
                if locked:
                    _unlock_file(lock_file)

    async def _discover_or_create_with_lock_async(self, thread_id: str, sandbox_id: str, *, user_id: str | None = None) -> str:
        """Async counterpart to ``_discover_or_create_with_lock``."""
        paths = get_paths()
        effective_user_id = self._effective_acquire_user_id(user_id)
        lock_path = await run_sync_lifecycle_operation(self._thread_lock_path, paths, thread_id, sandbox_id, user_id=effective_user_id)

        lock_file = None
        locked = False

        def open_owned():
            nonlocal lock_file
            lock_file = _open_lock_file(lock_path)

        try:
            # Retain a late returned FD inside the owned worker. Cancellation
            # drains opening before finally closes it, even without a return.
            await run_sync_lifecycle_operation(open_owned)
            while not locked:
                locked = await run_sync_lifecycle_operation(_try_lock_file_exclusive, lock_file)
                if not locked:
                    await asyncio.sleep(0.02)
            # Re-check in-process caches under the file lock in case another
            # thread in this process won the race while we were waiting.
            cached_id = await run_sync_lifecycle_operation(self._recheck_cached_sandbox, thread_id, sandbox_id, user_id=effective_user_id)
            if cached_id is not None:
                return cached_id

            # Backend discovery is sync because local discovery may inspect
            # Docker and perform a health check; keep it off the event loop.
            discovered = await run_sync_lifecycle_operation(self._discover_thread_sandbox, thread_id, sandbox_id, user_id=effective_user_id)
            if discovered is not None:
                await run_sync_lifecycle_operation(self._check_sandbox_reuse_policy, discovered, effective_user_id)
                if discovered.requires_replacement:
                    replaced = await run_sync_lifecycle_operation(
                        self._replace_incompatible_sandbox,
                        discovered,
                        time.time(),
                    )
                    if not replaced:
                        raise SandboxPolicyReplacementDeferredError(sandbox_id)
                else:
                    # Registration publishes ownership, which is blocking store
                    # IO (filesystem or network depending on the backend) — same
                    # reason every other step in this coroutine is offloaded.
                    return await run_sync_lifecycle_operation(self._register_discovered_sandbox, thread_id, discovered, user_id=effective_user_id)

            # Keep the entire async create lifecycle under the cross-process flock.
            # Shielding only individual to_thread workers is insufficient: cancellation
            # after backend.create() would otherwise discard SandboxInfo before readiness
            # and registration/cleanup run, then finally release the flock over an
            # unregistered deterministic container. Only its wait for a free slot,
            # before anything is created, ends at the caller's Stop.
            with stoppable_acquisition() as stop:
                return await await_drained(self._create_sandbox_async(thread_id, sandbox_id, user_id=effective_user_id), on_cancel=stop)
        finally:
            try:
                if locked:
                    await run_sync_lifecycle_operation(_unlock_file, lock_file)
            finally:
                if lock_file is not None:
                    await run_sync_lifecycle_operation(lock_file.close)

    @native_cleanup(refused=DestroyOutcome.UNKNOWN)
    def _destroy_unready_sandbox(self, sandbox_id: str, info: SandboxInfo) -> DestroyOutcome:
        """Tear down a freshly-created container whose readiness check failed.

        The container was started by the backend but never reached ready, so it
        never entered ``_register_created_sandbox``. The create path publishes
        an ``own:`` lease before it starts waiting (see ``_mark_starting``), so
        for the readiness budget the container is ours in the store; but a peer
        can still have taken it over in the meantime (a retried turn for the
        same thread that discovered the container once it answered, #4248), and
        the registration-failure callers reach here with no lease at all.
        Without a claim, a stop that lands on a container a peer has handed to a
        turn is a cross-instance kill (#4206).

        Claim the teardown lease first so this reap path is gated by the same
        ownership guard as every other destroy (``_destroy_warm_entry``,
        ``_drop_unhealthy_reserved``); fail closed (leave the container for the
        peer to reap via its own reconciliation) if a peer already owns it or
        the ownership store cannot answer.

        The claim alone is only the cross-**instance** half: it succeeds against
        our own lease by design, so it says nothing about this process. The
        same-process half is the local teardown reservation, taken first and
        held across the whole path — between the readiness timeout and the
        claim, ``_reconcile_orphans`` (idle checker, every 60s) can see this
        container running, untracked, and past its recovery grace, and park it
        in ``_warm_pool``; the subsequent claim would still succeed and the
        stop would land on an entry this instance has just adopted, leaving a
        dead warm entry for the next reclaim to hand out. The predicate checks
        the id is absent from both the active and warm maps; the reservation
        makes that check and the teardown mark one critical section, so no
        adopt/acquire can slip between them (same pairing as
        ``_destroy_warm_entry``).
        """
        if isinstance(self._backend, RemoteSandboxBackend) and (info.provenance != PROVENANCE_CREATED or not info.container_id):
            # An idempotent POST can return a peer's existing Pod. Neither
            # rollback nor a durable cleanup retry may claim that generation.
            return DestroyOutcome.UNKNOWN
        record_teardown_attempt()
        if not self._reserve_local_teardown(
            sandbox_id,
            lambda: sandbox_id not in self._sandboxes and sandbox_id not in self._sandbox_infos and sandbox_id not in self._warm_pool,
        ):
            record_teardown_refusal()
            logger.warning(
                "Not destroying unready sandbox %s: adopted or being torn down by this instance",
                sandbox_id,
            )
            return DestroyOutcome.UNKNOWN
        try:
            if not self._claim_ownership(sandbox_id, for_destroy=True):
                record_teardown_refusal()
                logger.warning(
                    "Not destroying unready sandbox %s: owned by another instance or ownership unavailable",
                    sandbox_id,
                )
                return DestroyOutcome.UNKNOWN
            with self._held_teardown_lease(sandbox_id):
                outcome, _error = self._backend_destroy(info)
            if outcome is DestroyOutcome.ABSENT:
                record_resource_teardown()
                bridge = getattr(self, "_native_creation", None)
                if isinstance(bridge, NativeCreateBridge):
                    bridge.handoffs.confirmed_absent(info)
            else:
                # Never handed out, but started by us: a set that did not go
                # away is still ours to finish, so it is tracked for retry.
                self._quarantine_after_failed_destroy(sandbox_id, info, outcome, identity=None)
            return outcome
        finally:
            self._finish_local_teardown(sandbox_id)

    def _retire_absent_quarantine(self, sandbox_id: str) -> None:
        """Retry fenced cleanup and retire records only after confirmed absence."""
        info = SandboxInfo(sandbox_id, "")
        store = self._quarantine_store()
        if not store.contains(info):
            return
        if not self._reserve_local_teardown(
            sandbox_id,
            lambda: sandbox_id not in self._sandboxes and sandbox_id not in self._sandbox_infos and sandbox_id not in self._warm_pool,
        ):
            raise SandboxPolicyReplacementDeferredError(
                sandbox_id,
                reason="is quarantined and still tracked; its cleanup is deferred until the in-flight teardown finishes",
            )
        try:
            if not self._claim_ownership(sandbox_id, for_destroy=True):
                raise SandboxPolicyReplacementDeferredError(
                    sandbox_id,
                    reason="is quarantined and owned by a peer; its cleanup is deferred until that owner releases it",
                )
            with self._held_teardown_lease(sandbox_id):
                self._complete_quarantined_teardown(sandbox_id, store, retire_replaced=True)
        finally:
            self._finish_local_teardown(sandbox_id)

    def _remember_failed_teardown(self, sandbox_id: str, info: SandboxInfo) -> None:
        """Fence an uncertain stop before dropping its retry metadata."""
        with self._lock:
            self._cleanup_retry_ids = getattr(self, "_cleanup_retry_ids", set()) | {sandbox_id}
        info.requires_replacement = True
        self._quarantine_store().mark(info)

    def _complete_quarantined_teardown(self, sandbox_id: str, store: SandboxQuarantine, *, retire_replaced: bool, expected_info: SandboxInfo | None = None) -> bool:
        """Retry under the caller's local reservation and ownership heartbeat."""
        if self._backend.is_absent(sandbox_id) is not True:
            inspect_runtime = getattr(self._backend, "inspect_runtime", None)
            if not callable(inspect_runtime):
                raise RuntimeError(f"Runtime inspection is unavailable for sandbox {sandbox_id}")
            current = inspect_runtime(sandbox_id)
            if current is not None:
                if not isinstance(current, SandboxInfo) or current.sandbox_id != sandbox_id:
                    raise RuntimeError(f"Runtime inspection returned invalid identity for sandbox {sandbox_id}")
                # A replacement can share the logical ID while its Service
                # is still unavailable. Do not stop that unquarantined
                # runtime; create can repair its endpoint and validate the
                # actual provisioning mode. The replacement itself proves
                # the fenced generations are absent (logical IDs are unique
                # per Pod/container), so prune only those stale records —
                # a full retire() would also wipe a fence a peer may have
                # just written for this live generation.
                if not store.contains(current):
                    if retire_replaced:
                        store.retire_replaced_generations(current)
                        with self._lock:
                            getattr(self, "_cleanup_retry_ids", set()).discard(sandbox_id)
                    return False
                if isinstance(self._backend, RemoteSandboxBackend) and (not store.contains_generation(current) or (expected_info is not None and expected_info.container_id != current.container_id)):
                    raise SandboxPolicyReplacementDeferredError(sandbox_id, reason="does not match the quarantined Pod generation")
                # Inspection recovers runtime identity, but replacement
                # cleanup must also remove its previous policy resources.
                current.requires_replacement = True
                self._backend.destroy(current)
            # DELETE acceptance cannot prove the Pod/container vanished.
            # Also recheck when it disappeared between our observations.
            if self._backend.is_absent(sandbox_id) is not True:
                raise SandboxPolicyReplacementDeferredError(
                    sandbox_id,
                    reason="is quarantined and its previous runtime is still present; the fence is retained",
                )
        self._backend.complete_absent_teardown(sandbox_id)
        store.retire(SandboxInfo(sandbox_id, ""))
        with self._lock:
            getattr(self, "_cleanup_retry_ids", set()).discard(sandbox_id)
        return True

    def _cleanup_failed_creation(self, sandbox_id, info):
        """Retain exact fresh creation when fenced cleanup cannot prove absence."""
        try:
            outcome = self._destroy_unready_sandbox(sandbox_id, info)
        except Exception:
            if not self._managed_pool_required() or info.provenance != PROVENANCE_CREATED:
                raise
            logger.warning("Managed post-create cleanup is unconfirmed for %s", sandbox_id, exc_info=True)
            outcome = DestroyOutcome.UNKNOWN
        if self._managed_pool_required() and info.provenance == PROVENANCE_CREATED and outcome is not DestroyOutcome.ABSENT:
            self._quarantine_after_failed_destroy(sandbox_id, info, DestroyOutcome.UNKNOWN, identity=info.owner)

    @staticmethod
    def _may_repeat_slow_start(sandbox_id: str, error: Exception, repeat_until: float | None) -> bool:
        """Whether this failed create may be made once more under the same slot and lock.

        Only for an attempt that ran out of time before its container was requested
        and is proved withdrawn, and only while the readiness budget, counted from the
        first attempt, has not passed. ``None`` says the one repeat is used.
        """
        if repeat_until is None or not isinstance(error, NativeCreateUnconfirmed) or not error.only_slow or _monotonic() >= repeat_until:
            return False
        logger.warning("Sandbox %s was slow to start and its attempt was withdrawn; trying once more", sandbox_id)
        return True

    def _create_sandbox(self, thread_id: str | None, sandbox_id: str, *, user_id: str | None = None, allow_eviction: bool = True) -> str:
        effective_user_id = self._effective_acquire_user_id(user_id)
        with self._owner_admission_scope(effective_user_id):
            return self._create_sandbox_in_owner(thread_id, sandbox_id, user_id=effective_user_id, allow_eviction=allow_eviction)

    def _create_sandbox_in_owner(
        self,
        thread_id: str | None,
        sandbox_id: str,
        *,
        user_id: str | None = None,
        allow_eviction: bool = True,
    ) -> str:
        """Create a new sandbox via the backend.

        Args:
            thread_id: Optional thread ID.
            sandbox_id: The sandbox ID to use.
            allow_eviction: Whether a full replica set may evict its oldest
                warm entry for this create. A turn's acquisition may; a
                prewarm may not, because stopping a container some thread
                will reclaim to build one no thread has asked for yet is a
                trade against the person at the keyboard.

        Returns:
            The sandbox_id.

        Raises:
            RuntimeError: If sandbox creation or readiness check fails.
        """
        self._retire_absent_quarantine(sandbox_id)
        effective_user_id = self._effective_acquire_user_id(user_id)
        self._assert_chat_runtime(get_paths())
        extra_mounts = self._get_extra_mounts(thread_id, user_id=effective_user_id)
        provision_lark_cli_runtime = self._lark_integration_active(effective_user_id)
        provision_lark_cli_broker = self._lark_broker_active(effective_user_id)
        config_mount_exclusion_root = self._local_config_mount_exclusion_root(
            thread_id,
            user_id=effective_user_id,
        )
        self._validate_planned_chat_mounts(thread_id, effective_user_id, extra_mounts, config_mount_exclusion_root)

        # Admission first: the slot is reserved, an id reserved for teardown is
        # refused, and a saturated deployment is refused -- all before a
        # container is asked for, an unrelated warm set is stopped for it, or
        # an attempt is journaled.
        self._admit_create(sandbox_id, allow_eviction=allow_eviction)
        native_reservation = self._begin_native_creation_call(sandbox_id)
        native_context = NATIVE_CREATE_RESERVATION.set(native_reservation) if native_reservation is not None else None
        try:
            create_kwargs = {}
            from deerflow.spaces.chat_paths import ChatStoragePaths

            paths = get_paths()
            if isinstance(paths, ChatStoragePaths) and isinstance(self._backend, LocalContainerBackend):
                create_kwargs["storage_labels"] = dict(paths.mounts(thread_id, user_id=effective_user_id).labels)
            if config_mount_exclusion_root is not None and not isinstance(self._backend, RemoteSandboxBackend):
                create_kwargs["config_mount_exclusion_root"] = config_mount_exclusion_root
            if isinstance(self._backend, RemoteSandboxBackend):
                create_kwargs["skills_container_path"] = self._configured_skills_container_path()
            budget = self.sandbox_ready_timeout()
            if _acquisition_cancelled():
                # Stopped after the slot was reserved (an eviction runs in
                # between): send no create, rather than build a set only to
                # stop it. The ``finally`` below releases the slot.
                raise _AcquisitionCancelledError(sandbox_id)
            repeat_until = _monotonic() + budget
            while True:
                record_create_attempt()
                try:
                    with phase_span(TurnPhase.SANDBOX_CREATE):
                        info = self._backend.create(
                            thread_id,
                            sandbox_id,
                            extra_mounts=extra_mounts or None,
                            user_id=effective_user_id,
                            provision_lark_cli_runtime=provision_lark_cli_runtime,
                            provision_lark_cli_broker=provision_lark_cli_broker,
                            **create_kwargs,
                        )
                    break
                except SandboxCreationError as exc:
                    record_failed_attempt()
                    self._cleanup_failed_creation(sandbox_id, exc.info)
                    raise
                except Exception as exc:
                    record_failed_attempt()
                    if not self._may_repeat_slow_start(sandbox_id, exc, repeat_until):
                        raise
                    if _acquisition_cancelled() or acquisition_stopped():
                        raise _AcquisitionCancelledError(sandbox_id) from exc
                    with self._lock:
                        if self._shutdown_called:
                            raise RuntimeError("Sandbox provider is shut down") from exc
                        self._require_runtime_admission()
                    repeat_until = None
            self._record_create_provenance(info)
            self._own_before_readiness(sandbox_id, info)

            # Wait for sandbox to be ready
            readiness_kwargs = {"headers": info.request_headers} if info.request_headers else {}
            # A worker-thread acquisition's Stop (see ``_ACQUISITION_CANCELLED``)
            # ends this wait too, for a container this call started: a cold
            # start is the longest thing an acquisition waits for, and the
            # caller that pressed Stop is waiting on this thread. One the
            # backend found running was not this call's to tear down; it
            # answers its first probe and the cancelled caller undoes it by
            # origin, which parks it.
            stop = _ACQUISITION_CANCELLED.get()
            if stop is not None and getattr(info, "provenance", "unknown") == PROVENANCE_CREATED:
                readiness_kwargs["cancelled"] = stop
            with phase_span(TurnPhase.SANDBOX_READINESS):
                ready = wait_for_sandbox_ready(info.sandbox_url, timeout=budget, **readiness_kwargs)
            if not ready:
                stopped = "cancelled" in readiness_kwargs and stop.is_set()
                if not stopped:
                    record_failed_attempt()
                # Ours in the store, but never handed out: tear it down under
                # the same fences as every other reap, and fail closed if a
                # peer took it over in the meantime (#4248). A stopped start
                # is torn down the same way, before its caller's Stop returns,
                # so no container or slot outlives the turn that asked for it.
                self._destroy_unready_sandbox(sandbox_id, info)
                if stopped:
                    raise _AcquisitionCancelledError(sandbox_id)
                raise RuntimeError(f"Sandbox {sandbox_id} failed to become ready within {budget:g}s at {info.sandbox_url}")

            return self._register_created_sandbox(thread_id, sandbox_id, info, user_id=effective_user_id)
        finally:
            try:
                self._finish_native_creation_call(sandbox_id, native_reservation)
            finally:
                self._unmark_starting(sandbox_id, native_reservation=native_reservation)
                if native_context is not None:
                    NATIVE_CREATE_RESERVATION.reset(native_context)

    def _record_create_provenance(self, info: SandboxInfo) -> None:
        """Classify one create result by the backend's own word for it.

        A backend that stays silent is warned about once; the journal's
        ``unknown_create_results`` is the per-turn signal.
        """
        provenance = getattr(info, "provenance", "unknown")
        if provenance == PROVENANCE_CREATED:
            record_acquisition_source(AcquisitionSource.CREATED)
        elif provenance == PROVENANCE_REDISCOVERED:
            record_acquisition_source(AcquisitionSource.REDISCOVERED)
        else:
            record_acquisition_source(AcquisitionSource.UNKNOWN_PROVENANCE)
            with self._lock:
                warned = getattr(self, "_warned_unknown_provenance", False)
                self._warned_unknown_provenance = True
            if not warned:
                logger.warning(
                    "Sandbox backend %s does not report whether create started or found %s; an unknown result is never treated as a creation",
                    type(self._backend).__name__,
                    info.sandbox_id,
                )
        record_create_result(provenance)

    def _own_before_readiness(self, sandbox_id: str, info: SandboxInfo) -> None:
        """Take *sandbox_id*'s lease before waiting for it to become ready.

        Registration takes the lease again once the container answers; taking
        it here first is what stops a peer's reconciliation from adopting the
        container mid-start (see ``_mark_starting``). Same fail-closed rule as
        registration: a container whose ownership could not be published, or
        whose id a peer is tearing down, is torn down under the fences (which
        refuse if the store still cannot answer) and the acquisition fails now
        rather than after a wait that cannot succeed.
        """
        from deerflow.spaces.chat_paths import ChatStoragePaths

        paths = get_paths()
        if self._managed_pool_required() and isinstance(paths, ChatStoragePaths) and not paths.has_personal_files and info.provenance == PROVENANCE_CREATED and info.chat_storage_enabled is True:
            info.mountless_provider = self
            bridge = getattr(self, "_native_creation", None)
            if isinstance(bridge, NativeCreateBridge) and bridge.handoffs.known_returned(info):
                info._native_journal_bridge = bridge
        try:
            self._assert_managed_container(info, teardown=True)
            self._publish_ownership(sandbox_id)
        except (OwnershipBackendError, SandboxBeingDestroyedError, StorageHostUnqualified):
            logger.error("Could not take ownership of new sandbox %s before its readiness wait; attempting ownership-fenced cleanup", sandbox_id)
            self._cleanup_failed_creation(sandbox_id, info)
            raise

    async def _rollback_unready_after_cancellation(self, sandbox_id: str, info: SandboxInfo) -> None:
        """Tear down a container whose readiness wait was cancelled.

        The wait itself is cancellation-safe (the probe in flight is cancelled
        and the client closed), but the container keeps running, owned by this
        process and tracked nowhere; left alone it would sit unowned for a
        lease TTL and then be adopted as a warm entry that may never answer. So
        the same ownership-fenced destroy the timeout path uses runs here, in a
        worker thread that a second cancellation cannot interrupt: the rollback
        is drained to completion and the cancellation re-raised by the caller.
        """
        rollback = asyncio.ensure_future(asyncio.to_thread(self._destroy_unready_sandbox, sandbox_id, info))
        while True:
            try:
                await asyncio.shield(rollback)
                return
            except asyncio.CancelledError:
                if rollback.done():
                    return
            except Exception:
                logger.warning("Ownership-fenced rollback of cancelled sandbox %s failed", sandbox_id, exc_info=True)
                return

    def _validate_planned_chat_mounts(self, thread_id, user_id, extra_mounts, exclusion_root):
        from deerflow.spaces.backings import BackingUnavailable
        from deerflow.spaces.chat_paths import ChatStoragePaths

        paths = get_paths()
        if isinstance(paths, ChatStoragePaths):
            if not isinstance(self._backend, LocalContainerBackend):
                raise BackingUnavailable("Chat storage requires the qualified local Docker provider")
            mounts = paths.mounts(thread_id, user_id=user_id)
            mounts.validate_sources()
            self._backend.validate_planned_thread_mounts(extra_mounts, mounts=mounts, protected_roots=paths.protected_roots, config_mount_exclusion_root=exclusion_root)

    async def _create_sandbox_async(self, thread_id: str | None, sandbox_id: str, *, user_id: str | None = None) -> str:
        effective_user_id = self._effective_acquire_user_id(user_id)
        with self._owner_admission_scope(effective_user_id):
            return await self._create_sandbox_async_in_owner(thread_id, sandbox_id, user_id=effective_user_id)

    async def _create_sandbox_async_in_owner(self, thread_id: str | None, sandbox_id: str, *, user_id: str | None = None) -> str:
        """Async counterpart to ``_create_sandbox``."""
        await run_sync_lifecycle_operation(self._retire_absent_quarantine, sandbox_id)
        effective_user_id = self._effective_acquire_user_id(user_id)
        await run_sync_lifecycle_operation(self._assert_chat_runtime, get_paths())
        extra_mounts = await run_sync_lifecycle_operation(self._get_extra_mounts, thread_id, user_id=effective_user_id)
        provision_lark_cli_runtime = await run_sync_lifecycle_operation(self._lark_integration_active, effective_user_id)
        provision_lark_cli_broker = await run_sync_lifecycle_operation(self._lark_broker_active, effective_user_id)
        config_mount_exclusion_root = await run_sync_lifecycle_operation(
            self._local_config_mount_exclusion_root,
            thread_id,
            user_id=effective_user_id,
        )
        await run_sync_lifecycle_operation(self._validate_planned_chat_mounts, thread_id, effective_user_id, extra_mounts, config_mount_exclusion_root)

        # The same admission decision the sync path makes, in its cancellable
        # form. This path used to have no budget at all: it read the count,
        # evicted if it could and created regardless, so two concurrent async
        # creates could each find the last slot and each take it.
        await self._admit_create_async(sandbox_id)
        native_reservation = self._begin_native_creation_call(sandbox_id)
        native_context = NATIVE_CREATE_RESERVATION.set(native_reservation) if native_reservation is not None else None
        try:
            create_kwargs = {}
            from deerflow.spaces.chat_paths import ChatStoragePaths

            paths = get_paths()
            if isinstance(paths, ChatStoragePaths) and isinstance(self._backend, LocalContainerBackend):
                create_kwargs["storage_labels"] = dict(paths.mounts(thread_id, user_id=effective_user_id).labels)
            if config_mount_exclusion_root is not None:
                create_kwargs["config_mount_exclusion_root"] = config_mount_exclusion_root
            if isinstance(self._backend, RemoteSandboxBackend):
                create_kwargs["skills_container_path"] = self._configured_skills_container_path()
            budget = self.sandbox_ready_timeout()
            repeat_until = _monotonic() + budget
            while True:
                record_create_attempt()
                try:
                    with phase_span(TurnPhase.SANDBOX_CREATE):
                        info = await run_sync_lifecycle_operation(
                            self._backend.create,
                            thread_id,
                            sandbox_id,
                            extra_mounts=extra_mounts or None,
                            user_id=effective_user_id,
                            provision_lark_cli_runtime=provision_lark_cli_runtime,
                            provision_lark_cli_broker=provision_lark_cli_broker,
                            **create_kwargs,
                        )
                    break
                except SandboxCreationError as exc:
                    record_failed_attempt()
                    await run_sync_lifecycle_operation(self._cleanup_failed_creation, sandbox_id, exc.info)
                    raise
                except Exception as exc:
                    record_failed_attempt()
                    if not self._may_repeat_slow_start(sandbox_id, exc, repeat_until):
                        raise
                    # The callers of a chat's acquisition wait it out, so the end of
                    # its run does not cancel this task. It arrives as the signal of
                    # ``acquisition_stop``, which admission reads for the first
                    # attempt and this same check reads for the second.
                    with self._lock:
                        self._check_async_capacity_admission_locked()
                    repeat_until = None
            self._record_create_provenance(info)
            # Ownership is blocking store IO, offloaded like every other step here.
            await run_sync_lifecycle_operation(self._own_before_readiness, sandbox_id, info)

            # Wait for sandbox to be ready without blocking the event loop.
            readiness_kwargs = {"headers": info.request_headers} if info.request_headers else {}
            try:
                with phase_span(TurnPhase.SANDBOX_READINESS):
                    ready = await wait_for_sandbox_ready_async(
                        info.sandbox_url,
                        timeout=budget,
                        **readiness_kwargs,
                    )
            except asyncio.CancelledError:
                await self._rollback_unready_after_cancellation(sandbox_id, info)
                raise
            if not ready:
                # Ours in the store, but never handed out: tear it down under
                # the same fences as every other reap, and fail closed if a
                # peer took it over in the meantime (#4248).
                record_failed_attempt()
                await run_sync_lifecycle_operation(self._destroy_unready_sandbox, sandbox_id, info)
                raise RuntimeError(f"Sandbox {sandbox_id} failed to become ready within {budget:g}s at {info.sandbox_url}")

            # Registration publishes ownership (blocking store IO), so it is offloaded
            # like every other blocking step on this path.
            return await run_sync_lifecycle_operation(self._register_created_sandbox, thread_id, sandbox_id, info, user_id=effective_user_id)
        finally:
            try:
                await await_drained(run_sync_lifecycle_operation(self._finish_native_creation_call, sandbox_id, native_reservation))
            finally:
                self._unmark_starting(sandbox_id, native_reservation=native_reservation)
                if native_context is not None:
                    NATIVE_CREATE_RESERVATION.reset(native_context)

    def get(self, sandbox_id: str) -> Sandbox | None:
        """Get a sandbox by ID. Updates last activity timestamp.

        Stays a pure in-memory lookup: async tool paths call this directly on the
        event loop (``ensure_sandbox_initialized_async``), so it must not touch
        the ownership store — that is blocking filesystem or network IO depending
        on the backend. Ownership is published off the event loop on
        acquire/reclaim and refreshed by the renewal thread (see
        ``_renew_owned_leases``).

        Args:
            sandbox_id: The ID of the sandbox.

        Returns:
            The sandbox instance if found, None otherwise.
        """
        with self._lock:
            self._require_runtime_admission()
            if sandbox_id in getattr(self, "_cleanup_pending", {}):
                # Quarantine is a lifecycle state, not a warm-pool detail: a
                # set whose cleanup did not confirm is never usable, whichever
                # map still names it.
                return None
            if self._being_torn_down_locally(sandbox_id):
                # A reaper in this process has reserved the id: the teardown
                # decision is taken and the entry stays tracked only so a
                # refused claim can recover. A lookup made after that decision
                # gets nothing and refreshes nothing; once the reservation is
                # released the handle answers again if the claim refused. Same
                # critical section as the answer, so the check is never stale.
                return None
            if sandbox_id in getattr(self, "_cleanup_retry_ids", set()):
                return None
            sandbox = self._sandboxes.get(sandbox_id)
            if self._local_recovery_required(sandbox):
                return None
            if sandbox is not None:
                self._last_activity[sandbox_id] = time.monotonic()
        return sandbox

    def _get_for_cleanup(self, sandbox_id):
        """Existing-client command-scope cleanup only; no admission or refresh."""
        with self._lock:
            return self._sandboxes.get(sandbox_id)

    def get_scoped(
        self,
        sandbox_id: str,
        *,
        thread_id: str,
        user_id: str,
    ) -> Sandbox | None:
        """Return a cached client only for its recorded user/thread identity."""
        key = self._thread_key(thread_id, user_id)
        with self._lock:
            self._require_runtime_admission()
            if sandbox_id in getattr(self, "_cleanup_retry_ids", set()):
                return None
            if self._thread_sandboxes.get(key) != sandbox_id:
                return None
            if self._active_sandbox_identity.get(sandbox_id) != key:
                return None
            sandbox = self._sandboxes.get(sandbox_id)
            if self._local_recovery_required(sandbox):
                return None
            if sandbox is not None:
                self._last_activity[sandbox_id] = time.monotonic()
            return sandbox

    def release(self, sandbox_id: str) -> None:
        """Release a sandbox from active use.

        Healthy sandboxes are parked in the warm pool for fast reuse. An unsafe
        implicit shell or ambiguous session creation is quarantined by runtime
        generation before destruction, so a failed stop cannot make discovery
        or a restarted Gateway erase unresolved server-side state.

        Release is best-effort at turn teardown: recycle failures are logged
        rather than propagated to the completed agent run.

        Args:
            sandbox_id: The ID of the sandbox to release.
        """
        with get_sandbox_lease_manager(self).reserve_idle_teardown(sandbox_id) as reserved:
            if not reserved:
                logger.info("Deferring release of sandbox %s: an execution holder or another teardown is still active", sandbox_id)
                return
            self._release_idle_sandbox(sandbox_id)

    def _release_for_lease(self, sandbox_id: str, expected_client: Sandbox) -> None:
        # The lease manager holds the idle reservation across this handoff.
        self._release_idle_sandbox(sandbox_id, expected_client=expected_client)

    def _release_idle_sandbox(self, sandbox_id: str, *, expected_client: Sandbox | None = None) -> None:
        """Park or recycle while new execution bindings are excluded."""
        with self._lock:
            recycle_sandbox = self._sandboxes.get(sandbox_id)
            if expected_client is not None and recycle_sandbox is not expected_client:
                return
            if self._local_recovery_required(recycle_sandbox):
                # Keep its exact runtime and charge for the next admitted acquire.
                # A holder's finally block supplies no fresh runtime authority.
                return

        # At this boundary every admitted operation has drained. Any remaining
        # pending create is abandoned, so conservatively retire its runtime.
        # Read pending first so a pending -> ambiguous transition cannot slip
        # between the two checks and accidentally enter the warm pool.
        if recycle_sandbox is not None and (getattr(recycle_sandbox, "has_pending_session_creates", False) is True or recycle_sandbox.requires_container_recycle or self._cleanup_pending_for(sandbox_id) is not None):
            logger.warning(
                "Recycling sandbox %s instead of returning it to the warm pool after an uncertain shell outcome",
                sandbox_id,
            )
            try:
                self._destroy_tracked(
                    sandbox_id,
                    still_reapable=lambda: self._sandboxes.get(sandbox_id) is recycle_sandbox,
                )
            except Exception:
                logger.error(
                    "Failed to recycle quarantined sandbox %s",
                    sandbox_id,
                    exc_info=True,
                )
            return

        info = None
        sandbox = None
        thread_keys_to_remove: list[tuple[str, str]] = []

        with self._lock:
            if expected_client is not None and self._sandboxes.get(sandbox_id) is not expected_client:
                return
            sandbox = self._sandboxes.pop(sandbox_id, None)
            info = self._sandbox_infos.pop(sandbox_id, None)
            thread_keys_to_remove = [key for key, sid in self._thread_sandboxes.items() if sid == sandbox_id]
            for key in thread_keys_to_remove:
                del self._thread_sandboxes[key]
            active_identity = self._active_sandbox_identity.pop(sandbox_id, None)
            self._last_activity.pop(sandbox_id, None)
            # Park in warm pool — container keeps running
            if info and sandbox_id not in self._warm_pool:
                detach = getattr(sandbox, "detach_default_shell", None)
                if callable(detach):
                    state = detach()
                    # Optional for legacy/custom test clients; only the real
                    # shell continuation belongs on this metadata entry.
                    if isinstance(state, tuple) and len(state) == 2 and isinstance(state[0], str):
                        info.default_shell_state = state
                self._warm_pool[sandbox_id] = (info, time.monotonic())
                self._warm_pool_identity[sandbox_id] = thread_keys_to_remove[0] if thread_keys_to_remove else active_identity
            # Either way a waiter should look again: a parked container frees
            # no slot but is the cheapest one to evict, and reaching the else
            # branch means the active entry that just went away was the last
            # thing counting this set at all.
            self._wake_capacity_waiters_locked()

        if sandbox is not None:
            # Defense-in-depth: close() already swallows its own errors; this
            # guard only protects against a future close() that misbehaves, so
            # host-side client cleanup can never block parking in the warm pool.
            try:
                sandbox.close()
            except Exception as e:
                logger.warning(f"Error closing sandbox {sandbox_id} during release: {e}")

        # Keep the lease while warm so a peer cannot adopt+destroy before we
        # reclaim, re-establishing it if it lapsed during a long turn. Never
        # raises: the turn is already over, so a store problem must not surface
        # through after_agent, and the renewal thread (which covers warm entries)
        # is the actual guarantee — this only narrows the window.
        if info is not None:
            # Same staleness as the renewal thread: the refresh is a store round
            # trip, and the thread's next turn can reclaim this warm entry while
            # it is in flight. Only drop it if nothing re-acquired it since.
            epoch = self._acquire_epoch_of(sandbox_id)
            if not self._refresh_ownership(sandbox_id):
                logger.warning("Sandbox %s is owned by another instance; releasing it from this warm pool", sandbox_id)
                self._forget_lost_sandbox(sandbox_id, expected_epoch=epoch)

        logger.info(f"Released sandbox {sandbox_id} to warm pool (container still running)")

    def destroy(self, sandbox_id: str) -> bool:
        """Destroy a sandbox: stop the container and free all resources.

        Unlike release(), this actually stops the container.  Use this for
        explicit cleanup, capacity-driven eviction, or shutdown.

        The host-side HTTP client owned by the cached ``AioSandbox`` instance is
        closed alongside backend/container destruction so no client/socket
        resources leak (#2872).

        Args:
            sandbox_id: The ID of the sandbox to destroy.

        Returns:
            True when the container was destroyed. False when teardown was
            deferred because an execution/upload holder or a peer teardown is
            still active — the sandbox stays tracked and the deferred destroy
            is retried by the release/idle paths once the holders drain.
        """
        return self._destroy_tracked(sandbox_id, still_reapable=lambda: True)

    @native_cleanup(refused=False)
    def _destroy_tracked(self, sandbox_id: str, *, still_reapable: Callable[[], bool], force: bool = False) -> bool:
        """``destroy()`` with a caller-supplied "is this still reapable" gate.

        Callers that decided to destroy *earlier* (the idle checker) pass their
        own predicate so the decision is re-validated in the same critical
        section that reserves the teardown. ``destroy()`` itself passes a
        constant: an explicit destroy is a decision made now.
        """
        record_teardown_attempt()
        reservation = contextlib.nullcontext(True) if force else get_sandbox_lease_manager(self).reserve_idle_teardown(sandbox_id)
        with reservation as reserved:
            if not reserved:
                record_teardown_refusal()
                logger.info("Deferring destroy of sandbox %s: an execution holder or another teardown is still active", sandbox_id)
                return False
            if not self._reserve_local_teardown(sandbox_id, still_reapable):
                record_teardown_refusal()
                logger.info("Skipping destroy of sandbox %s: re-acquired by this instance or already being torn down", sandbox_id)
                return False
            try:
                return self._destroy_reserved(sandbox_id)
            finally:
                self._finish_local_teardown(sandbox_id)

    def _destroy_reserved(self, sandbox_id: str) -> bool:
        with self._lock:
            sandbox = self._sandboxes.get(sandbox_id)
            info = self._sandbox_infos.get(sandbox_id)
            if info is None and (warm := self._warm_pool.get(sandbox_id)) is not None:
                info = warm[0]
        recovering = self._local_recovery_required(sandbox) or (self._local_docker_recovery() and info is not None and info.runtime_recovery_required)
        if recovering:
            self._assert_local_recovery_teardown(info)
            info.runtime_recovery_required = True
        store = self._quarantine_store()
        with self._lock:
            retry_cleanup = sandbox_id in getattr(self, "_cleanup_retry_ids", set())
        retry_cleanup = retry_cleanup or (info is None and store.contains(SandboxInfo(sandbox_id, "")))
        if getattr(sandbox, "has_pending_session_creates", False) is True or getattr(sandbox, "requires_container_recycle", False) is True or (retry_cleanup and info is not None):
            if info is None:
                raise RuntimeError(f"Cannot quarantine sandbox {sandbox_id} without its runtime metadata")
            # All destroy paths must persist before claiming/untracking. If
            # storage fails, retain the dirty client and its renewal lease so
            # a later idle/shutdown/explicit destroy retries this same fence.
            info.requires_replacement = True
            store.mark(info)

        # Keep both the local reservation and ownership fence through the stop.
        # A failed stop must preserve a generation-bound cleanup target before
        # losing its in-process metadata, or a second destroy falsely succeeds.
        if not self._claim_ownership(sandbox_id, for_destroy=True):
            record_teardown_refusal()
            logger.warning("Refusing to destroy sandbox %s: owned by another instance", sandbox_id)
            return False

        if retry_cleanup:
            # A previous failed stop may have lost its endpoint or been replaced
            # under the same logical ID. Use the existing authoritative probes.
            with self._held_teardown_lease(sandbox_id):
                if info is not None:
                    self._remove_tracked_sandbox(sandbox_id, expected_info=info)
                if sandbox is not None:
                    try:
                        if recovering or isinstance(self._backend, RemoteSandboxBackend):
                            sandbox.close(cleanup_sessions=False)
                        else:
                            sandbox.close()
                    except Exception as e:
                        logger.warning(f"Error closing sandbox {sandbox_id} during destroy: {e}")
                return self._complete_quarantined_teardown(sandbox_id, store, retire_replaced=False, expected_info=info)

        with self._lock:
            identity = self._active_sandbox_identity.get(sandbox_id) or self._warm_pool_identity.get(sandbox_id)
        sandbox, info, _ = self._remove_tracked_sandbox(sandbox_id)

        if sandbox is not None:
            # Defense-in-depth: close() already swallows its own errors; this
            # guard only protects against a future close() that misbehaves, so
            # host-side client cleanup can never block container destruction.
            try:
                if recovering or isinstance(self._backend, RemoteSandboxBackend):
                    sandbox.close(cleanup_sessions=False)
                else:
                    sandbox.close()
            except Exception as e:
                logger.warning(f"Error closing sandbox {sandbox_id} during destroy: {e}")
            # Closed here: the shared tail below must not close it a second time.
            sandbox = None

        if info:
            # The marker must outlast the stop, not the TTL it was written with,
            # and the heartbeat releases it on exit — on both outcomes. On a
            # failed stop the container is probably still up, so a marker left
            # behind would refuse its own thread's `take()` until the TTL lapses;
            # the error still propagates out of the `with` (`shutdown()` logs per
            # sandbox off it), it is just no longer this method's job to release.
            with self._held_teardown_lease(sandbox_id):
                outcome, error = self._backend_destroy(info)
            if outcome is DestroyOutcome.ABSENT:
                record_resource_teardown()
                logger.info(f"Destroyed sandbox {sandbox_id}")
            else:
                # Untracked before the stop (so no reclaim could race it); a set
                # that is not confirmed absent must not stay untracked, or it
                # would be a freed slot with a container still behind it.
                self._quarantine_after_failed_destroy(sandbox_id, info, outcome, identity=identity)
                raise SandboxCleanupIncompleteError(sandbox_id, outcome, cause=error) from error
        else:
            self._remove_tracked_sandbox(sandbox_id)
            # No container to stop, so no teardown lease was held: clear the
            # marker the claim above wrote, so an untracked id cannot leave a
            # lease stuck in `del:`.
            self._release_ownership(sandbox_id)
        if sandbox is not None:
            try:
                sandbox.close()
            except Exception as e:
                logger.warning(f"Error closing sandbox {sandbox_id} during destroy: {e}")
        return True

    def reset(self) -> None:
        """Release process-local acquire workers when this instance is detached."""
        self._check_sync_lifecycle()
        self._stop_prewarm_worker()
        self._stop_teardown_finisher(timeout=0)
        discard_sandbox_lease_manager(self)
        self._acquire_serializer.close()
        self._acquire_worker_executor.shutdown(wait=False, cancel_futures=True)

    def shutdown(self) -> None:
        """Shutdown all sandboxes. Thread-safe and idempotent."""
        self._check_sync_lifecycle()
        with self._lock:
            # Closed under the lock that guards every active/warm commit, so no
            # acquire can install a sandbox after the snapshot below.
            self._admission_closed = True
            if self._shutdown_called:
                return
            self._shutdown_called = True
            self._wake_capacity_waiters_locked()

        try:
            self._stop_prewarm_worker()
            self._stop_teardown_finisher()
            self._stop_idle_checker()
            self._stop_prewarm_reaper()
            # Stop renewing before detaching tracked ownership: the destroy paths
            # claim ownership themselves, and a renewal racing teardown can
            # re-publish leases we are about to drop. A bounded join timeout must
            # fail closed so a retry still owns every active and warm entry.
            self._stop_lease_renewal()
        except Exception:
            with self._lock:
                self._shutdown_called = False
            raise

        # Do not detach tracked sandboxes before the maintenance workers are
        # known stopped. If a bounded join fails, a retry must still own every
        # active and warm entry. Snapshotted, not cleared: `_destroy_warm_entry`
        # re-validates the parked entry's identity inside its reservation and
        # pops it on a confirmed stop; a set whose stop does not confirm stays
        # parked and pending, the shape every other failed warm destroy leaves.
        with self._lock:
            pending = getattr(self, "_cleanup_retry_ids", set())
            sandbox_ids = list(set(self._sandboxes) | pending)
            warm_items = [(sid, item) for sid, item in self._warm_pool.items() if sid not in pending]

        logger.info(f"Shutting down {len(sandbox_ids)} active + {len(warm_items)} warm-pool sandbox(es)")

        failed: set[str] = set()
        with removal_rule(Background()):
            for sandbox_id in sandbox_ids:
                try:
                    # Shutdown has stopped the maintenance workers and closes the
                    # entire provider. Retries must also clean unfinished executions
                    # whose client was already detached after a failed stop.
                    destroyed = self._destroy_tracked(sandbox_id, still_reapable=lambda: True, force=True)
                    if not destroyed:
                        failed.add(sandbox_id)
                except Exception as e:
                    failed.add(sandbox_id)
                    logger.error(f"Failed to destroy sandbox {sandbox_id} during shutdown: {e}")
                self._let_go_unconfirmed(sandbox_id)

            for sandbox_id, (info, _) in warm_items:
                # The helper removes successful entries under its reservation and
                # preserves failed ones in tracking or quarantine for the next attempt.
                try:
                    destroyed = self._destroy_warm_entry(sandbox_id, info, reason="shutdown", still_reapable=lambda sid=sandbox_id, expected=info: self._warm_pool.get(sid, (None,))[0] is expected)
                except Exception as e:
                    logger.error(f"Failed to destroy warm-pool sandbox {sandbox_id} during shutdown: {e}")
                    destroyed = False
                if not destroyed:
                    failed.add(sandbox_id)
                self._let_go_unconfirmed(sandbox_id)

        # A known peer owns its own cleanup. Unknown ownership or a failed stop
        # must retain the record, manager and backend for an explicit retry.
        for sandbox_id in list(failed):
            epoch = self._acquire_epoch_of(sandbox_id)
            try:
                owner = self._ownership.owner(sandbox_id)
            except OwnershipBackendError:
                continue
            if owner is not None and owner != self._owner_id:
                self._forget_lost_sandbox(sandbox_id, expected_epoch=epoch)
                with self._lock:
                    if sandbox_id not in self._sandboxes and sandbox_id not in self._warm_pool:
                        failed.remove(sandbox_id)
                        getattr(self, "_cleanup_retry_ids", set()).discard(sandbox_id)

        if failed:
            with self._lock:
                self._shutdown_called = False
                self._cleanup_retry_ids = getattr(self, "_cleanup_retry_ids", set()) | failed
            raise RuntimeError(f"Failed to destroy {len(failed)} sandbox(es) during AIO shutdown; retry shutdown")

        try:
            self._ownership.close()
        except Exception as e:
            logger.warning(f"Error closing sandbox ownership store during shutdown: {e}")

        discard_sandbox_lease_manager(self)
        self._acquire_serializer.close()
        self._acquire_worker_executor.shutdown(wait=False, cancel_futures=True)

    def _stop_teardown_finisher(self, *, timeout: float = 5) -> None:
        finisher = getattr(self, "_teardown_finisher", None)
        if finisher is not None:
            finisher.stop(timeout=timeout)

    def _let_go_unconfirmed(self, sandbox_id: str) -> None:
        """Nothing renews or retries a set after shutdown, and its lease would refuse the next Gateway's recovery for a TTL.

        A stop still running keeps its marker, because a peer must not take that container.
        """
        with self._lock:
            unconfirmed = sandbox_id in self._warm_pool and sandbox_id not in self._local_teardown
        if unconfirmed:
            self._release_ownership(sandbox_id)

    def _check_sync_lifecycle(self):
        from deerflow_extension_api.storage import StorageUnsupported

        host = self._storage_host()
        if host is not None and host.is_owner_loop:
            raise StorageUnsupported("Chat storage lifecycle must be drained off the owning loop")
