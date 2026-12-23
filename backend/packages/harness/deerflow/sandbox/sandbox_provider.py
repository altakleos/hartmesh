import asyncio
import logging
import signal
import threading
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from deerflow.config import get_app_config
from deerflow.reflection import resolve_class
from deerflow.sandbox.exceptions import SandboxRuntimeError
from deerflow.sandbox.lease import run_sync_lifecycle_operation
from deerflow.sandbox.sandbox import Sandbox

if TYPE_CHECKING:
    from deerflow.skills.projection import SkillProjectionPaths


class SandboxProvider(ABC):
    """Abstract base class for sandbox providers"""

    uses_thread_data_mounts: bool = False
    # Ordinary chat My files and Shared are independent of the thread data mount.
    uses_personal_and_shared_mounts: bool = False
    needs_upload_permission_adjustment: bool = True
    # Capability for enforcing a lead Agent's physical skill view across the
    # provider's current Agent-accessible tool surface. Host-backed providers
    # must return False whenever shell access can bypass managed path mappings.
    supports_agent_skill_isolation: bool = False
    # Opt in only when acquire/reuse itself exposes the prepared thread view,
    # without a separate sync_agent_skills upload before tools can access it.
    supports_lazy_agent_skill_isolation: bool = False

    @property
    def python_libraries_profile(self) -> str | None:
        """Verified image declaration frozen at provider startup, if supported."""
        return None

    _signal_handlers_deferred = False

    def _register_signal_handlers(self) -> None:
        """Install process signal handlers for providers that own sandbox resources."""

    def _register_or_defer_signal_handlers(self) -> None:
        if threading.current_thread() is threading.main_thread():
            self._register_signal_handlers()
        else:
            self._signal_handlers_deferred = True

    def require_isolated_skill_scope(self) -> None:
        """Require isolation and a live workspace shared with the thread sandbox."""
        from deerflow.agent_instances.runtime import current_environment
        from deerflow.config.paths import get_paths
        from deerflow.spaces.chat_paths import ChatStoragePaths

        provider_name = type(self).__name__
        managed = getattr(self, "requires_managed_chat_storage_validation", None)
        if managed is None:
            managed = getattr(self, "requires_chat_storage_validation", False)
        if current_environment() is not None or isinstance(get_paths(), ChatStoragePaths) or managed is True:
            raise SandboxRuntimeError("Attached workspaces require the current conversation's admitted skill projection")
        if not self.supports_agent_skill_isolation:
            raise SandboxRuntimeError(f"Sandbox provider {provider_name} cannot enforce subagent skill filesystem isolation")
        if not self.uses_thread_data_mounts:
            raise SandboxRuntimeError(
                f"Sandbox provider {provider_name} cannot share the thread workspace with a separate subagent skill view. "
                "For a task with a live lead using the default shared skill catalog, configure an explicit matching skills list on the lead to reuse its sandbox. "
                "For request-scoped skill storage or separate skill views, use a provider with shared thread storage."
            )

    @contextmanager
    def gateway_signal_handlers(self) -> Iterator[None]:
        """Install a worker-built provider's SIGHUP fallback for the Gateway lifespan."""
        if not self._signal_handlers_deferred or not hasattr(signal, "SIGHUP") or threading.current_thread() is not threading.main_thread():
            yield
            return

        previous = signal.getsignal(signal.SIGHUP)
        if previous is None:  # A native handler cannot be restored with signal.signal().
            yield
            return
        self._register_signal_handlers()
        installed = signal.getsignal(signal.SIGHUP)
        self._signal_handlers_deferred = False
        try:
            yield
        finally:
            if signal.getsignal(signal.SIGHUP) is installed:
                signal.signal(signal.SIGHUP, previous)
            self._signal_handlers_deferred = True

    @abstractmethod
    def acquire(self, thread_id: str | None = None, *, user_id: str | None = None) -> str:
        """Acquire a sandbox environment and return its ID.

        Returns:
            The ID of the acquired sandbox environment.
        """
        pass

    async def acquire_async(self, thread_id: str | None = None, *, user_id: str | None = None) -> str:
        """Acquire a sandbox without blocking the event loop.

        Most sandbox providers expose a synchronous lifecycle API because local
        Docker/provisioner operations are blocking. Async runtimes should call
        this method so those blocking operations run in a worker thread instead
        of stalling the event loop.
        """
        return await asyncio.to_thread(self.acquire, thread_id, user_id=user_id)

    def sync_agent_skills(
        self,
        sandbox_id: str,
        *,
        thread_id: str,
        user_id: str,
        projection: "SkillProjectionPaths",
    ) -> None:
        """Synchronize a prepared thread skill projection into a sandbox.

        Bind-mount providers observe the stable projection roots directly and
        use this no-op implementation. Upload-based providers override it.
        """

    async def sync_agent_skills_async(
        self,
        sandbox_id: str,
        *,
        thread_id: str,
        user_id: str,
        projection: "SkillProjectionPaths",
    ) -> None:
        """Async wrapper that keeps lifecycle ownership until sync finishes."""
        await run_sync_lifecycle_operation(
            self.sync_agent_skills,
            sandbox_id,
            thread_id=thread_id,
            user_id=user_id,
            projection=projection,
        )

    @abstractmethod
    def get(self, sandbox_id: str) -> Sandbox | None:
        """Get a sandbox environment by ID.

        Args:
            sandbox_id: The ID of the sandbox environment to retain.
        """
        pass

    def _get_for_cleanup(self, sandbox_id: str) -> Sandbox | None:
        """Private lease-release lookup; providers may keep it open to cleanup."""
        return self.get(sandbox_id)

    def get_scoped(
        self,
        sandbox_id: str,
        *,
        thread_id: str,
        user_id: str,
    ) -> Sandbox | None:
        """Return an active sandbox only when it belongs to this identity.

        This hook must remain a non-blocking in-memory lookup. Providers that
        do not implement identity-aware lookup fail closed; the caller then
        resolves the canonical sandbox through ``acquire``.
        """
        del sandbox_id, thread_id, user_id
        return None

    @abstractmethod
    def release(self, sandbox_id: str) -> None:
        """Release a sandbox environment.

        Args:
            sandbox_id: The ID of the sandbox environment to destroy.
        """
        pass

    def stop_for_user(self, user_id: str) -> int | None:
        """Stop the sandboxes of a person whose account is off, whoever started them; blocking.

        Answers how many are left, and may be asked again until none is. One
        that is in use is left to the run that uses it, which was asked to stop,
        and counts as left. Optional: ``None`` from a provider that can't stop, or
        name, the sandboxes of one person. Its idle time is no answer either: a
        Gateway that starts takes a parked sandbox over, and its time begins anew.
        """
        del user_id
        return None

    def reset(self) -> None:
        """Clear cached state that survives provider instance replacement.

        Provider overrides can release resources and make the instance unusable.
        """
        pass

    def sandbox_network_mode(self) -> str:
        """Return the provider's effective outbound network mode."""
        return "open"

    def sandbox_network_temporary_grant_ttl(self) -> int:
        return 300

    def consume_network_policy_events(self, sandbox_id: str) -> list[dict[str, object]]:
        """Claim the oldest unsurfaced trusted-proxy event for a sandbox.

        Providers without a managed network policy use the empty default.
        """
        del sandbox_id
        return []

    async def consume_network_policy_events_async(self, sandbox_id: str) -> list[dict[str, object]]:
        return await run_sync_lifecycle_operation(
            self.consume_network_policy_events,
            sandbox_id,
        )

    def deny_pending_network_policy_events(self, sandbox_id: str) -> bool:
        """Atomically deny all unsurfaced trusted-proxy events for a sandbox."""
        del sandbox_id
        return False

    async def deny_pending_network_policy_events_async(self, sandbox_id: str) -> bool:
        return await run_sync_lifecycle_operation(
            self.deny_pending_network_policy_events,
            sandbox_id,
        )

    def network_policy_request_pending(self, sandbox_id: str, request_id: str) -> bool | None:
        """Whether the surfaced request can receive its first decision, or None without a policy receipt reader."""
        return None

    def decide_network_policy_request(self, sandbox_id: str, request_id: str, decision: str) -> bool:
        """Apply a user decision to one trusted-proxy event."""
        del sandbox_id, request_id, decision
        return False

    async def decide_network_policy_request_async(self, sandbox_id: str, request_id: str, decision: str) -> bool:
        return await run_sync_lifecycle_operation(
            self.decide_network_policy_request,
            sandbox_id,
            request_id,
            decision,
        )


_default_sandbox_provider: SandboxProvider | None = None
# Guards every read and write of `_default_sandbox_provider`. The singleton is
# reachable from more than one OS thread (e.g. the main event loop and the Feishu
# channel thread, which runs its own loop), so a bare check-then-create can double
# initialize the provider, and an unsynchronized reset/shutdown racing a get can
# hand a caller `None` or a torn instance. Every access to the global below takes
# this lock, including the read+return in `get_sandbox_provider()`.
#
# The lock guards only the reference swap. Provider callbacks (`__init__`,
# `reset()`, `shutdown()`) and the dynamic import in `resolve_class()` run
# *outside* the lock: they are plugin-supplied (`config.sandbox.use` resolves to
# an arbitrary class) and may be slow or, worse, re-enter these lifecycle
# functions. Holding a non-reentrant `threading.Lock` across them would
# self-deadlock such a provider and would block every concurrent `get()` during a
# slow teardown. Keeping callbacks off the lock avoids both.
_provider_lock = threading.Lock()

# Number of hosts (the Gateway lifespan) currently owning provider shutdown.
# Providers built while it is positive leave SIGTERM/SIGINT to the host, which
# drains in-flight runs before calling `shutdown_sandbox_provider()`. Guarded by
# `_provider_lock`; read by provider constructors, never under it.
_host_shutdown_owners = 0


@contextmanager
def hold_sandbox_shutdown_ownership() -> Iterator[None]:
    """Declare that the host, not provider signal handlers, shuts sandboxes down.

    Enter this before any provider can be built. Providers built inside it skip
    their SIGTERM/SIGINT handlers and keep the SIGHUP fallback, since uvicorn
    does not handle SIGHUP. A provider built earlier keeps the handlers it
    already installed.
    """
    global _host_shutdown_owners
    with _provider_lock:
        _host_shutdown_owners += 1
    try:
        yield
    finally:
        with _provider_lock:
            _host_shutdown_owners -= 1


def host_owns_sandbox_shutdown() -> bool:
    """Return whether a host currently owns sandbox provider shutdown."""
    with _provider_lock:
        return _host_shutdown_owners > 0


def get_initialized_sandbox_provider() -> SandboxProvider | None:
    """Return the provider only when another lifecycle path initialized it."""
    with _provider_lock:
        return _default_sandbox_provider


def get_initialized_execution_provider() -> SandboxProvider | None:
    """Read the prepared execution provider without initializing a fallback."""
    from deerflow.agent_instances.runtime import current_environment

    environment = current_environment()
    if environment is not None:
        return environment.provider
    return get_initialized_sandbox_provider()


def get_sandbox_provider(**kwargs) -> SandboxProvider:
    from deerflow.agent_instances.contract import AgentDenied
    from deerflow.agent_instances.runtime import current_environment

    environment = current_environment()
    if environment is not None:
        if environment.provider is None:
            raise AgentDenied("Instance storage is not admitted; requester sandbox fallback is forbidden")
        return environment.provider
    return get_baseline_sandbox_provider(**kwargs)


def lazy_output_requires_sandbox() -> bool:
    """Choose first-result storage without starting a provider before authorization."""
    from deerflow.agent_instances.contract import AgentDenied
    from deerflow.agent_instances.runtime import current_environment

    if current_environment() is not None:
        raise AgentDenied("Resident storage requires the run's own sandbox")
    provider = get_initialized_sandbox_provider()
    if provider is not None:
        return getattr(provider, "requires_instance_bound_leases", False) is True and not provider.uses_thread_data_mounts
    try:
        config = get_app_config()
    except FileNotFoundError:
        from deerflow.config.app_config import peek_loaded_app_config

        # A standalone host may never have had a config. Losing a loaded
        # config cannot grant a host path in place of remote storage.
        if peek_loaded_app_config() is not None:
            raise
        return False
    cls = resolve_class(config.sandbox.use, SandboxProvider)
    if getattr(cls, "requires_instance_bound_leases", False) is not True:
        return False
    # Mirror AIO's backend selection before construction. The operator's
    # mount override wins for both local containers and remote provisioners.
    mounted = getattr(config.sandbox, "thread_data_mounts", None)
    return not mounted if mounted is not None else bool(getattr(config.sandbox, "provisioner_url", None))


async def get_lazy_output_provider_async() -> SandboxProvider:
    """Start authorized unmounted AIO off-loop, then honor main-thread cleanup."""
    provider = None

    def resolve() -> SandboxProvider:
        nonlocal provider
        provider = get_sandbox_provider()
        return provider

    def finish_registration() -> None:
        # Only the installed winner can own signals. Its own registration
        # respects the host's shutdown policy.
        if provider is None or threading.current_thread() is not threading.main_thread():
            return
        if provider is get_initialized_sandbox_provider() and provider._signal_handlers_deferred:
            # Consume the deferred attempt before registration. If the OS
            # accepts only some handlers, retrying could make a handler its
            # own predecessor when it forwards the signal.
            provider._signal_handlers_deferred = False
            provider._register_signal_handlers()

    try:
        installed = await run_sync_lifecycle_operation(resolve)
    except asyncio.CancelledError:
        # The worker drained. Cleanup failure must never turn cancellation
        # into an ordinary inline tool result.
        try:
            finish_registration()
        except Exception:
            logging.getLogger(__name__).warning("Signal registration failed after cancelled output startup", exc_info=True)
        raise
    finish_registration()
    return installed


def get_baseline_sandbox_provider(**kwargs) -> SandboxProvider:
    """Get the sandbox provider singleton.

    Returns a cached singleton instance. Use `reset_sandbox_provider()` to clear
    the cache, or `shutdown_sandbox_provider()` to properly shutdown and clear.

    Returns:
        A sandbox provider instance.
    """
    global _default_sandbox_provider
    # Fast path: a single locked read so a concurrent reset/shutdown can't null
    # the global between the check and the return.
    with _provider_lock:
        if _default_sandbox_provider is not None:
            return _default_sandbox_provider

    # Cold start. Resolve + construct outside the lock: the import and the
    # provider constructor are plugin code and must not run under a non-reentrant
    # lock. The construction may race another caller; we reconcile under the lock.
    config = get_app_config()
    cls = resolve_class(config.sandbox.use, SandboxProvider)
    provider = cls(**kwargs)

    with _provider_lock:
        if _default_sandbox_provider is None:
            _default_sandbox_provider = provider
            return provider
        # We lost the install race: another thread got there first. `winner` is
        # read under the same lock, so it is always a live instance, never None.
        winner = _default_sandbox_provider

    # Discard the instance we just built (outside the lock). For providers with
    # side-effectful constructors (e.g. AioSandboxProvider starts an idle-checker
    # thread), this tears down the orphan so it does not leak — issue #3721.
    if hasattr(provider, "shutdown"):
        provider.shutdown()
    return winner


def _detach_sandbox_provider(expected_provider=None):
    """Check a lifecycle guard outside the singleton lock before detaching."""
    global _default_sandbox_provider
    while True:
        with _provider_lock:
            provider = expected_provider if expected_provider is not None else _default_sandbox_provider
        if provider is None:
            return None
        guard = getattr(provider, "_check_sync_lifecycle", None)
        if callable(guard):
            guard()
        with _provider_lock:
            if expected_provider is not None or _default_sandbox_provider is provider:
                if _default_sandbox_provider is provider:
                    _default_sandbox_provider = None
                return provider


def reset_sandbox_provider() -> None:
    """Reset the sandbox provider singleton.

    This clears the cached instance without calling shutdown directly.
    The next call to `get_sandbox_provider()` will create a new instance.
    Useful for testing or when switching configurations.

    Providers can override `reset()` to clear any module-level state they keep
    alive across instances (for example, `LocalSandboxProvider`'s cached
    `LocalSandbox` singleton). Without it, config/mount changes would not take
    effect on the next acquire().

    A provider override can release active sandboxes during reset.
    Otherwise, active sandboxes become orphaned.
    Do not reuse the detached provider after reset.
    Use `shutdown_sandbox_provider()` for proper cleanup.
    """
    # Detach the reference under the lock, then run the provider's `reset()`
    # callback outside it (see the `_provider_lock` note).
    provider = _detach_sandbox_provider()
    if provider is not None:
        from deerflow.sandbox.lease import discard_sandbox_lease_manager

        discard_sandbox_lease_manager(provider)
        provider.reset()


def shutdown_sandbox_provider(*, expected_provider: SandboxProvider | None = None) -> None:
    """Shutdown the provider, keeping failed cleanup reachable for retry.

    A provider installed concurrently takes precedence over a failed instance.
    Provider callbacks run outside the registry lock; discard execution leases
    only after successful shutdown.
    """
    global _default_sandbox_provider
    # Detach the reference under the lock, then run the (potentially slow)
    # `shutdown()` callback outside it (see the `_provider_lock` note).
    provider = _detach_sandbox_provider(expected_provider)
    if provider is not None and hasattr(provider, "shutdown"):
        from deerflow.sandbox.lease import discard_sandbox_lease_manager

        try:
            provider.shutdown()
        except BaseException:
            # Keep a failed cleanup reachable for a later shutdown call, without
            # replacing a new provider installed while this callback ran.
            with _provider_lock:
                if _default_sandbox_provider is None:
                    _default_sandbox_provider = provider
            raise
        else:
            discard_sandbox_lease_manager(provider)


def set_sandbox_provider(provider: SandboxProvider) -> None:
    """Set a custom sandbox provider instance.

    This allows injecting a custom or mock provider for testing purposes.

    Note: any previously installed provider is replaced but not shut down; the
    caller owns the lifecycle of the instance it is overwriting.

    Args:
        provider: The SandboxProvider instance to use.
    """
    global _default_sandbox_provider
    with _provider_lock:
        previous = _default_sandbox_provider
        _default_sandbox_provider = provider
    if previous is not None and previous is not provider:
        from deerflow.sandbox.lease import discard_sandbox_lease_manager

        discard_sandbox_lease_manager(previous)
