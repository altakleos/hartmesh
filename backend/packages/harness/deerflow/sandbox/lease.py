"""Execution-scoped leases for process-local sandbox use.

Provider ownership stores answer which Gateway instance may reap a remote
sandbox.  This module answers a different question: which concurrently running
agent executions inside one Gateway are still using the provider's active
client.  The last execution lease is the only one allowed to call
``SandboxProvider.release``.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from collections.abc import AsyncIterator, Callable, Iterator, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar, copy_context
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import anyio

from deerflow.sandbox.acquire_serialization import AcquireSerializer
from deerflow.sandbox.acquisition_stop import stoppable_acquisition
from deerflow.sandbox.exceptions import SandboxCapacityExceededError, SandboxNotFoundError
from deerflow.sandbox.sandbox import SANDBOX_COMMAND_CALL

if TYPE_CHECKING:
    from deerflow.sandbox.sandbox import Sandbox
    from deerflow.sandbox.sandbox_provider import SandboxProvider

logger = logging.getLogger(__name__)


SANDBOX_PREWARM_CONTEXT_KEY = "__deerflow_sandbox_prewarm"
SANDBOX_PREWARM_CLEANUP_CONTEXT_KEY = "__deerflow_sandbox_prewarm_cleanup"
_PREWARM_CLEANUP_MARKER = object()
SANDBOX_LEASE_OWNER_CONTEXT_KEY = "sandbox_lease_owner_id"
SANDBOX_COMMAND_SCOPE_CONTEXT_KEY = "sandbox_command_scope_id"
SANDBOX_SERVER_OWNED_CONTEXT_KEYS = frozenset(
    {
        SANDBOX_LEASE_OWNER_CONTEXT_KEY,
        SANDBOX_PREWARM_CONTEXT_KEY,
        SANDBOX_PREWARM_CLEANUP_CONTEXT_KEY,
        SANDBOX_COMMAND_SCOPE_CONTEXT_KEY,
    }
)


# A release may wait on a serializer held by an acquisition that itself
# needs a default worker. Keep that pool available even on a one-worker loop.
_release_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="sandbox-release")


async def _release_off_loop(release: Callable[..., None], *args: Any) -> None:
    await asyncio.wrap_future(_release_pool.submit(copy_context().run, release, *args))


async def _drain_task_after_cancellation[T](task: asyncio.Task[T]) -> T:
    """Wait for ``task`` even if the current task is cancelled again.

    Lifecycle reconciliation must keep its serializer until provider work has
    finished. Repeated cancellation is therefore remembered by the caller but
    cannot propagate into the reconciliation task or interrupt this drain.
    """
    while True:
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.done():
                return task.result()


async def run_sync_lifecycle_operation[T](func: Callable[..., T], /, *args: Any, _on_cancel: Callable[[], None] | None = None, **kwargs: Any) -> T:
    """Run blocking client work without letting cancellation outlive it.

    ``asyncio.to_thread`` cannot stop its worker when the awaiting task is
    cancelled. Sandbox cleanup must therefore wait for the worker before an
    outer execution/request fence is allowed to release its client holder.
    Repeated cancellation is remembered and propagated only after the worker
    has terminated; a late worker failure is logged without replacing the
    caller's cancellation.
    """
    operation_task = asyncio.create_task(asyncio.to_thread(func, *args, **kwargs))
    try:
        return await asyncio.shield(operation_task)
    except asyncio.CancelledError as cancellation:
        if _on_cancel is not None:
            try:
                _on_cancel()
            except Exception:
                logger.warning("Could not signal cancelled sandbox command", exc_info=True)
        try:
            await _drain_task_after_cancellation(operation_task)
        except Exception:
            logger.warning(
                "Cancelled sandbox client operation failed while draining",
                exc_info=True,
            )
        raise cancellation


async def run_sync_sandbox_command[T](sandbox: object, func: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """Run a blocking sandbox tool body, and stop its command if the call is cancelled.

    ``run_sync_lifecycle_operation`` guarantees the worker thread has finished
    before the fence around it is released, which is what keeps sandbox cleanup
    correct. On its own, though, that guarantee means a cancelled run waits for
    whatever the command was doing: on a deployment an operator turned an
    account off while its ``sleep 541`` was running, and the sandbox process and
    the stream ran on for another 537 s after the refusal was recorded.

    So cancellation is delivered to the command first. The abort runs off the
    event loop -- it may make network calls -- and every request it makes is
    bounded by the sandbox implementation, so a container that stops answering
    leaves the command's own timeout as the fallback rather than a second hang.
    The drain then returns as soon as the command dies.
    """
    call_id = uuid.uuid4().hex
    # Set before the task is created: a Task captures the current context, and
    # ``asyncio.to_thread`` copies it again for the worker, so the command the
    # tool body starts is attributable to this call and only this one.
    call_token = SANDBOX_COMMAND_CALL.set(call_id)
    try:
        operation_task = asyncio.create_task(asyncio.to_thread(func, *args, **kwargs))
    finally:
        SANDBOX_COMMAND_CALL.reset(call_token)
    try:
        return await asyncio.shield(operation_task)
    except asyncio.CancelledError as cancellation:
        await _abort_sandbox_commands(sandbox, call_id)
        try:
            await _drain_task_after_cancellation(operation_task)
        except Exception:
            logger.warning(
                "Cancelled sandbox command failed while draining",
                exc_info=True,
            )
        raise cancellation


async def _abort_sandbox_commands(sandbox: object, call_id: str) -> None:
    """Ask one sandbox to kill what this call is running, tolerating a provider that cannot.

    Scoped to the call, never to the sandbox: the lead agent and its subagents
    share one container, and a subagent's own timeout arrives here exactly like
    a person's Stop. The hook is additive, so a custom provider loaded by class
    path that does not implement it keeps the previous behaviour rather than
    failing a cancellation.
    """
    abort = getattr(sandbox, "abort_running_commands", None)
    if not callable(abort):
        return
    try:
        # The event loop's default pool may be occupied by the very
        # commands being stopped. AnyIO runs this on its own worker pool.
        await _drain_task_after_cancellation(asyncio.create_task(anyio.to_thread.run_sync(abort, call_id)))
    except Exception:
        logger.warning(
            "Failed to abort sandbox commands for a cancelled call; its command may run to its own timeout",
            exc_info=True,
        )


@dataclass(slots=True)
class SandboxClientLease:
    """One bounded caller's process-local hold on a sandbox client."""

    sandbox: object | None
    sandbox_id: str
    owner_id: str | None
    provider: SandboxProvider

    async def release(self) -> None:
        """Drop this holder after its final sandbox operation has drained."""
        if self.owner_id is None:
            return
        owner_id = self.owner_id
        self.owner_id = None
        await get_sandbox_lease_manager(self.provider).release_async(owner_id)

    async def run_sync[T](self, func: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        """Run one blocking client operation inside this lease boundary."""
        return await run_sync_lifecycle_operation(func, *args, **kwargs)


async def acquire_sandbox_client_lease(
    provider: SandboxProvider,
    thread_id: str,
    *,
    user_id: str,
    owner_prefix: str,
    release_on_last: bool = True,
) -> SandboxClientLease:
    """Acquire a unique holder and resolve its process-local client.

    This is the non-HTTP counterpart of Gateway request leases. Callers must
    keep the returned object through their last sandbox operation and release
    it in ``finally``. ``release_on_last=False`` is appropriate for upload
    synchronization: the upload fences a concurrent run but does not itself
    request that the warm sandbox be parked.
    """
    owner_id = f"{owner_prefix}:{uuid.uuid4()}"
    manager = get_sandbox_lease_manager(provider)
    sandbox_id = await manager.acquire_async(
        owner_id,
        thread_id,
        user_id=user_id,
        release_on_last=release_on_last,
    )
    try:
        sandbox = manager.get_bound_client(owner_id, sandbox_id)
    except BaseException:
        await manager.release_async(owner_id)
        raise
    return SandboxClientLease(
        sandbox=sandbox,
        sandbox_id=sandbox_id,
        owner_id=owner_id,
        provider=provider,
    )


@dataclass(frozen=True)
class _LeaseBinding:
    sandbox_id: str
    thread_key: tuple[str, str]
    release_on_last: bool = True
    client: object | None = None


@dataclass(slots=True)
class _AsyncAcquireGroup:
    """Async callers waiting on one user and thread at the same time."""

    callers: int = 0
    capacity_error: SandboxCapacityExceededError | None = None


def _snapshot_capacity_error(error: SandboxCapacityExceededError) -> SandboxCapacityExceededError | None:
    try:
        details = deepcopy(error.details)
    except Exception:
        # A custom provider may attach diagnostics that cannot be copied.
        logger.debug("Could not copy sandbox capacity error details", exc_info=True)
        return None
    # A provider may use an exception subclass with a different constructor.
    snapshot = SandboxCapacityExceededError(
        error.message,
        active=error.active,
        warm=error.warm,
        reserved=error.reserved,
        transitioning=error.transitioning,
        replicas=error.replicas,
        retry_after_seconds=error.retry_after_seconds,
        reason=error.reason,
        guidance=error.guidance,
    )
    snapshot.details = details
    return snapshot


@dataclass(slots=True)
class _ClientLifecycleObservation:
    revision: int = 0
    readers: int = 0


class SandboxClientTeardownInProgressError(RuntimeError):
    """A new holder must wait until the reserved client lifecycle finishes."""

    def __init__(self, sandbox_id: str):
        super().__init__(f"sandbox {sandbox_id} is reserved for teardown; retry after cleanup completes")
        self.sandbox_id = sandbox_id


class SandboxClientUnavailableError(SandboxNotFoundError):
    """Admission failed without a new holder; its acquire was reconciled.

    Existing borrowers can still defer provider release. This subtype lets
    request callers distinguish that reconciled failure from provider errors.
    """

    def __init__(self, sandbox_id: str):
        super().__init__("Sandbox not found after acquisition", sandbox_id=sandbox_id)


class SandboxLeaseManager:
    """Coordinate active agent users of one sandbox provider.

    Lifecycle transitions are serialized per user/thread key.  Metadata is
    protected separately so unrelated threads do not block each other's slow
    provider operations.
    """

    def __init__(self, provider: SandboxProvider):
        self._provider = provider
        self._metadata_lock = threading.RLock()
        self._serializer = AcquireSerializer[tuple[str, str]](
            thread_name_prefix="sandbox-execution-lease",
        )
        self._async_acquires: dict[tuple[str, str], _AsyncAcquireGroup] = {}
        self._bindings_by_owner: dict[str, _LeaseBinding] = {}
        self._owners_by_sandbox: dict[str, set[str]] = {}
        self._release_pending_by_sandbox: set[tuple[str, object | None]] = set()
        self._cleanup_reservations: set[str] = set()
        self._teardowns_by_sandbox: dict[str, tuple[int, int]] = {}
        self._client_lifecycle_observations: dict[str, _ClientLifecycleObservation] = {}

    @staticmethod
    def _thread_key(thread_id: str, user_id: str) -> tuple[str, str]:
        return user_id, thread_id

    @asynccontextmanager
    async def _hold_async_acquire(self, key: tuple[str, str]) -> AsyncIterator[_AsyncAcquireGroup]:
        # Enroll before waiting for the serializer, so queued callers can see
        # a capacity failure even if the provider never installs a binding.
        with self._metadata_lock:
            group = self._async_acquires.setdefault(key, _AsyncAcquireGroup())
            group.callers += 1
        try:
            async with self._serializer.hold_async(key):
                yield group
        finally:
            with self._metadata_lock:
                group.callers -= 1
                if group.callers == 0 and self._async_acquires.get(key) is group:
                    del self._async_acquires[key]

    async def _acquire_with_capacity_result(self, thread_id: str, user_id: str, key: tuple[str, str], group: _AsyncAcquireGroup) -> str:
        try:
            return await self._provider.acquire_async(thread_id, user_id=user_id)
        except SandboxCapacityExceededError as error:
            if error.reason in ("capacity", "capacity_backend", "capacity_initializing"):
                snapshot = _snapshot_capacity_error(error)
                if snapshot is not None:
                    with self._metadata_lock:
                        # A waiter retrying after a failed snapshot can belong
                        # to an older group that has already been removed.
                        if self._async_acquires.get(key) is group:
                            group.capacity_error = snapshot
                            del self._async_acquires[key]
            raise

    def _remove_binding_locked(
        self,
        owner_id: str,
        *,
        request_release: bool = True,
        current_client: object | None = None,
    ) -> tuple[_LeaseBinding | None, bool]:
        binding = self._bindings_by_owner.pop(owner_id, None)
        if binding is None:
            return None, False
        release_key = (binding.sandbox_id, binding.client)
        if request_release and binding.release_on_last:
            # Closing responsibility belongs to the sandbox lifecycle, not to
            # whichever holder happens to finish last. A normal owner may
            # leave while a fork/upload borrower is still using the client;
            # remember its close request until every holder is gone.
            self._release_pending_by_sandbox.add(release_key)
        owners = self._owners_by_sandbox.get(binding.sandbox_id)
        if owners is None:
            release_provider = release_key in self._release_pending_by_sandbox
            return binding, release_provider
        owners.discard(owner_id)
        if owners:
            if binding.client is not None and not request_release and not any(self._bindings_by_owner[owner].client is binding.client for owner in owners):
                self._release_pending_by_sandbox.discard(release_key)
            return binding, False
        self._owners_by_sandbox.pop(binding.sandbox_id, None)
        # A stale borrower can finish after the replacement's own last
        # holder. Honor only that client's independently requested release.
        if not request_release and current_client is not None and (binding.sandbox_id, current_client) in self._release_pending_by_sandbox:
            binding = replace(binding, client=current_client)
            release_key = (binding.sandbox_id, current_client)
        retired = {key for key in self._release_pending_by_sandbox if key[0] == binding.sandbox_id and key[1] is not binding.client}
        self._release_pending_by_sandbox.difference_update(retired)
        release_provider = release_key in self._release_pending_by_sandbox
        return binding, release_provider

    def _bind_locked(
        self,
        owner_id: str,
        sandbox_id: str,
        key: tuple[str, str],
        *,
        release_on_last: bool,
        storage_candidate: object = None,
        client: object | None = None,
    ) -> tuple[_LeaseBinding | None, bool]:
        self._require_provider_admission()
        if sandbox_id in self._cleanup_reservations:
            raise RuntimeError("Sandbox cleanup is in progress; acquire a fresh client")
        if sandbox_id in self._teardowns_by_sandbox:
            raise SandboxClientTeardownInProgressError(sandbox_id)
        if self._uses_exact_clients() and (client is None or self._cleanup_client(sandbox_id) is not client):
            raise SandboxClientUnavailableError(sandbox_id)
        self._check_storage_candidate(storage_candidate)
        existing = self._bindings_by_owner.get(owner_id)
        if existing is not None and existing.thread_key != key:
            raise RuntimeError(f"Sandbox lease owner {owner_id!r} cannot move between thread identities")
        if existing is not None and existing.sandbox_id == sandbox_id:
            # Ownership is monotonic for one execution. A normal owner may
            # later encounter a fork-restored view, but must not lose its
            # responsibility to park the provider. A borrowed owner can be
            # upgraded when it later performs a normal acquisition.
            if client is not existing.client or (release_on_last and not existing.release_on_last):
                self._bindings_by_owner[owner_id] = _LeaseBinding(
                    sandbox_id=sandbox_id,
                    thread_key=key,
                    release_on_last=existing.release_on_last or release_on_last,
                    client=client,
                )
            return None, False

        release_previous = False
        previous: _LeaseBinding | None = None
        if existing is not None:
            previous, release_previous = self._remove_binding_locked(owner_id)

        self._bindings_by_owner[owner_id] = _LeaseBinding(
            sandbox_id=sandbox_id,
            thread_key=key,
            release_on_last=release_on_last,
            client=client,
        )
        self._owners_by_sandbox.setdefault(sandbox_id, set()).add(owner_id)

        return previous, release_previous

    def _require_provider_admission(self):
        # Memory-only and no provider metadata lock: this is also called under
        # the holder lock. Never resolve a host or perform storage IO here.
        check = getattr(type(self._provider), "_require_runtime_admission", None)
        if callable(check):
            check(self._provider)

    def _uses_exact_clients(self) -> bool:
        return getattr(self._provider, "requires_instance_bound_leases", False) is True

    def _cleanup_client(self, sandbox_id):
        # Resolve the private hook on the type so duck-typed providers retain
        # their original get behavior.
        lookup = getattr(type(self._provider), "_get_for_cleanup", None)
        return lookup(self._provider, sandbox_id) if callable(lookup) else self._provider.get(sandbox_id)

    def _validate_storage_candidate(self, sandbox_id, key, *, allow_unscoped_borrow=False):
        if getattr(self._provider, "requires_chat_storage_validation", False) is not True:
            return None
        return self._provider.validate_storage_candidate(sandbox_id, thread_id=key[1], user_id=key[0], allow_unscoped_borrow=allow_unscoped_borrow)

    async def _validate_storage_candidate_async(self, sandbox_id, key, *, allow_unscoped_borrow=False):
        if getattr(self._provider, "requires_chat_storage_validation", False) is not True:
            return None
        return await self._provider.validate_storage_candidate_async(sandbox_id, thread_id=key[1], user_id=key[0], allow_unscoped_borrow=allow_unscoped_borrow)

    def _check_storage_candidate(self, token):
        # Incarnation comparison is pure and short: authorization and Docker
        # inspection already completed outside the metadata critical section.
        if getattr(self._provider, "requires_chat_storage_validation", False) is True and not self._provider.storage_candidate_is_current(token):
            from deerflow.spaces.backings import BackingUnavailable

            raise BackingUnavailable("Chat client changed before holder binding")

    def _release_unbound_acquire(self, sandbox_id: str, expected_client=None) -> None:
        """Undo a cancelled acquire when no admitted execution uses its result.

        The caller must still hold the serializer for the originating thread
        key.  That makes the owner check and provider release one transition:
        another execution for the same thread cannot bind the sandbox between
        them.
        """
        if self._uses_exact_clients() and (expected_client is None or self._cleanup_client(sandbox_id) is not expected_client):
            return
        with self._metadata_lock:
            # An unbound/cancelled acquire still owns cleanup responsibility.
            # A fork may already have borrowed its client with release_on_last
            # disabled; preserve the request until that borrower also drains.
            self._release_pending_by_sandbox.add((sandbox_id, expected_client))
        self._release_if_idle(sandbox_id, expected_client)

    @contextmanager
    def reserve_idle_teardown(self, sandbox_id: str) -> Iterator[bool]:
        """Atomically exclude holders without holding metadata locks over IO.

        New bindings, including forks with different thread keys, are rejected
        until the reservation exits. Synchronous provider cleanup can nest on
        the same worker thread; another worker must defer instead of waiting.
        Never acquire the per-thread serializer from this provider-facing hook.
        """
        worker = threading.get_ident()
        with self._metadata_lock:
            current = self._teardowns_by_sandbox.get(sandbox_id)
            granted = not self._owners_by_sandbox.get(sandbox_id) and (current is None or current[0] == worker)
            if granted:
                if current is None and (observation := self._client_lifecycle_observations.get(sandbox_id)) is not None:
                    observation.revision += 1
                self._teardowns_by_sandbox[sandbox_id] = (worker, current[1] + 1 if current else 1)
        try:
            yield bool(granted)
        finally:
            if granted:
                with self._metadata_lock:
                    _, depth = self._teardowns_by_sandbox[sandbox_id]
                    if depth == 1:
                        del self._teardowns_by_sandbox[sandbox_id]
                    else:
                        self._teardowns_by_sandbox[sandbox_id] = (worker, depth - 1)

    @contextmanager
    def _observe_client_lifecycle(self, sandbox_id: str) -> Iterator[tuple[_ClientLifecycleObservation, int]]:
        """Keep teardown history only while a client lookup is in flight."""
        with self._metadata_lock:
            if sandbox_id in self._teardowns_by_sandbox:
                raise SandboxClientTeardownInProgressError(sandbox_id)
            observation = self._client_lifecycle_observations.setdefault(sandbox_id, _ClientLifecycleObservation())
            observation.readers += 1
            revision = observation.revision
        try:
            yield observation, revision
        finally:
            with self._metadata_lock:
                observation.readers -= 1
                if observation.readers == 0:
                    del self._client_lifecycle_observations[sandbox_id]

    def _bind_live_client(
        self,
        owner_id: str,
        sandbox_id: str,
        key: tuple[str, str],
        *,
        release_on_last: bool,
        allow_unscoped_borrow: bool,
        storage_candidate: object = None,
        validate_storage: bool = False,
        expected_client: object = None,
    ) -> tuple[_LeaseBinding | None, bool] | None:
        with self._observe_client_lifecycle(sandbox_id) as (observation, revision):
            sandbox = self._provider.get(sandbox_id) if allow_unscoped_borrow else self._provider.get_scoped(sandbox_id, thread_id=key[1], user_id=key[0])
            if sandbox is None or (expected_client is not None and sandbox is not expected_client):
                return None
            if validate_storage:
                # Storage Spaces validate the live client's incarnation before
                # the bind, and only once the one lookup found a client.
                try:
                    storage_candidate = self._validate_storage_candidate(sandbox_id, key, allow_unscoped_borrow=allow_unscoped_borrow)
                except SandboxClientUnavailableError:
                    return None
            with self._metadata_lock:
                # A fork's different serializer cannot protect its earlier
                # lookup from a parent finishing teardown before this bind.
                if observation.revision != revision:
                    return None
                return self._bind_locked(owner_id, sandbox_id, key, release_on_last=release_on_last, storage_candidate=storage_candidate, client=sandbox if self._uses_exact_clients() else None)

    def _release_if_idle(self, sandbox_id: str, expected_client=None) -> None:
        with self.reserve_idle_teardown(sandbox_id) as reserved:
            if not reserved:
                return
            with self._metadata_lock:
                self._release_pending_by_sandbox.discard((sandbox_id, expected_client))
            if expected_client is not None and self._cleanup_client(sandbox_id) is not expected_client:
                return
            if expected_client is not None:
                self._provider._release_for_lease(sandbox_id, expected_client)
            else:
                self._provider.release(sandbox_id)

    def _active_owner_binding(
        self,
        owner_id: str,
        key: tuple[str, str],
        *,
        release_on_last: bool,
        allow_unscoped_borrow: bool = False,
        validate_storage: bool = True,
    ) -> str | None:
        """Return one live owner binding while the caller holds ``key``.

        Middleware may retain a checkpointed id before the provider discovers
        that its local client is gone. Treat that owner binding as stale so a
        later acquire rebuilds it instead of preserving an unusable id.
        """
        with self._metadata_lock:
            existing = self._bindings_by_owner.get(owner_id)
        if existing is None:
            return None
        if existing.thread_key != key:
            raise RuntimeError(f"Sandbox lease owner {owner_id!r} cannot move between thread identities")
        available = self._provider.get(existing.sandbox_id)
        if available is not None and (existing.client is None or available is existing.client):
            try:
                if validate_storage:
                    token = self._validate_storage_candidate(existing.sandbox_id, key, allow_unscoped_borrow=allow_unscoped_borrow)
            except SandboxClientUnavailableError:
                pass
            else:
                with self._metadata_lock:
                    self._require_provider_admission()
                    if validate_storage:
                        self._check_storage_candidate(token)
                    if self._bindings_by_owner.get(owner_id) is not existing:
                        raise RuntimeError("Sandbox holder changed during storage admission")
                    if existing.client is not None and self._cleanup_client(existing.sandbox_id) is not existing.client:
                        raise SandboxClientUnavailableError(existing.sandbox_id)
                    if release_on_last and not existing.release_on_last:
                        self._bindings_by_owner[owner_id] = _LeaseBinding(
                            sandbox_id=existing.sandbox_id,
                            thread_key=existing.thread_key,
                            release_on_last=True,
                            client=existing.client,
                        )
                return existing.sandbox_id

        if validate_storage:
            removed, release_provider = self._discard_missing_owner_binding(owner_id, key)
            if removed is not None and release_provider:
                self._release_if_idle(removed.sandbox_id, removed.client)
        return None

    def _discard_missing_owner_binding(self, owner_id, key):
        with self._metadata_lock:
            existing = self._bindings_by_owner.get(owner_id)
        if existing is None:
            return None, False
        if existing.thread_key != key:
            raise RuntimeError("Sandbox lease owner cannot move between thread identities")
        available = self._provider.get(existing.sandbox_id)
        if available is not None and (existing.client is None or available is existing.client):
            return None, False
        with self._metadata_lock:
            if self._bindings_by_owner.get(owner_id) is existing:
                return self._remove_binding_locked(owner_id, request_release=False, current_client=available)
        return None, False

    async def _active_owner_binding_async(self, owner_id, key, *, release_on_last, allow_unscoped_borrow=False):
        sandbox_id = self._active_owner_binding(owner_id, key, release_on_last=release_on_last, validate_storage=False)
        if sandbox_id is not None:
            try:
                token = await self._validate_storage_candidate_async(sandbox_id, key, allow_unscoped_borrow=allow_unscoped_borrow)
            except SandboxClientUnavailableError:
                pass
            else:
                with self._metadata_lock:
                    self._require_provider_admission()
                    self._check_storage_candidate(token)
                    binding = self._bindings_by_owner.get(owner_id)
                    if binding is None or binding.sandbox_id != sandbox_id or binding.thread_key != key:
                        raise RuntimeError("Sandbox holder changed during storage admission")
                    if binding.client is not None and self._cleanup_client(sandbox_id) is not binding.client:
                        raise SandboxClientUnavailableError(sandbox_id)
                return sandbox_id
        removed, release_provider = self._discard_missing_owner_binding(owner_id, key)
        if removed is not None and release_provider:
            await run_sync_lifecycle_operation(self._release_if_idle, removed.sandbox_id, removed.client)
        return None

    def _acquire_and_bind(
        self,
        owner_id: str,
        thread_id: str,
        user_id: str,
        key: tuple[str, str],
        *,
        release_on_last: bool,
    ) -> str:
        sandbox_id = self._provider.acquire(thread_id, user_id=user_id)
        client = self._cleanup_client(sandbox_id) if self._uses_exact_clients() else None
        try:
            if self._uses_exact_clients() and client is None:
                raise SandboxClientUnavailableError(sandbox_id)
            # Observe after acquire: its own inline replacement may legitimately
            # have torn down the old generation with this same logical id.
            token = self._validate_storage_candidate(sandbox_id, key)
            binding = self._bind_live_client(owner_id, sandbox_id, key, release_on_last=release_on_last, allow_unscoped_borrow=True, storage_candidate=token, expected_client=client)
            if binding is None:
                raise SandboxClientUnavailableError(sandbox_id)
            previous, release_previous = binding
        except BaseException:
            self._release_unbound_acquire(sandbox_id, client)
            raise
        if release_previous and previous is not None:
            self._release_if_idle(previous.sandbox_id, previous.client)
        return sandbox_id

    async def _acquire_and_bind_async(
        self,
        owner_id: str,
        thread_id: str,
        user_id: str,
        key: tuple[str, str],
        group: _AsyncAcquireGroup,
        *,
        release_on_last: bool,
    ) -> str:
        if group.capacity_error is not None and (snapshot := _snapshot_capacity_error(group.capacity_error)) is not None:
            # Each caller raises its own exception so tracebacks stay separate.
            raise snapshot

        async def acquire_candidate():
            sandbox_id = await self._acquire_with_capacity_result(thread_id, user_id, key, group)
            return sandbox_id, self._cleanup_client(sandbox_id) if self._uses_exact_clients() else None

        with stoppable_acquisition() as stop:
            acquire_task = asyncio.create_task(acquire_candidate())
        try:
            sandbox_id, client = await asyncio.shield(acquire_task)
        except asyncio.CancelledError as cancellation:
            # Provider implementations commonly offload container startup to a
            # worker thread, which cannot be stopped by cancelling the awaiter.
            # Reconcile the result before relinquishing the serializer. A wait
            # for a free slot has started nothing and ends at this signal.
            stop()
            try:
                sandbox_id, client = await _drain_task_after_cancellation(acquire_task)
            except Exception:
                logger.warning(
                    "Cancelled sandbox acquire failed during reconciliation",
                    exc_info=True,
                )
                raise cancellation
            rollback_task = asyncio.create_task(
                asyncio.to_thread(
                    self._release_unbound_acquire,
                    sandbox_id,
                    client,
                )
            )
            try:
                await _drain_task_after_cancellation(rollback_task)
            except Exception:
                logger.warning(
                    "Cancelled sandbox acquire rollback failed during reconciliation",
                    exc_info=True,
                )
            raise cancellation
        try:
            if self._uses_exact_clients() and client is None:
                raise SandboxClientUnavailableError(sandbox_id)
            token = await self._validate_storage_candidate_async(sandbox_id, key)
            binding = self._bind_live_client(owner_id, sandbox_id, key, release_on_last=release_on_last, allow_unscoped_borrow=True, storage_candidate=token, expected_client=client)
            if binding is None:
                raise SandboxClientUnavailableError(sandbox_id)
            previous, release_previous = binding
        except BaseException:
            await run_sync_lifecycle_operation(self._release_unbound_acquire, sandbox_id, client)
            raise
        if release_previous and previous is not None:
            await run_sync_lifecycle_operation(
                self._release_if_idle,
                previous.sandbox_id,
                previous.client,
            )
        return sandbox_id

    def retain(
        self,
        owner_id: str,
        sandbox_id: str,
        *,
        thread_id: str,
        user_id: str,
        release_on_last: bool = True,
    ) -> None:
        """Attach an execution to an inherited or checkpointed sandbox id.

        ``release_on_last=False`` is for a borrower: it fences the client and
        owns command-scope cleanup without requesting a park itself. A normal
        owner's earlier park request can still be deferred until it drains.
        """
        key = self._thread_key(thread_id, user_id)
        with self._serializer.hold(key):
            token = self._validate_storage_candidate(sandbox_id, key)
            client = self._provider.get_scoped(sandbox_id, thread_id=thread_id, user_id=user_id) if self._uses_exact_clients() else None
            with self._metadata_lock:
                previous, release_previous = self._bind_locked(
                    owner_id,
                    sandbox_id,
                    key,
                    release_on_last=release_on_last,
                    storage_candidate=token,
                    client=client,
                )
            if release_previous and previous is not None:
                self._release_if_idle(previous.sandbox_id, previous.client)

    async def retain_async(
        self,
        owner_id: str,
        sandbox_id: str,
        *,
        thread_id: str,
        user_id: str,
        release_on_last: bool = True,
    ) -> None:
        """Async attach without blocking the event loop on a lifecycle lock."""
        key = self._thread_key(thread_id, user_id)
        async with self._serializer.hold_async(key):
            token = await self._validate_storage_candidate_async(sandbox_id, key)
            client = self._provider.get_scoped(sandbox_id, thread_id=thread_id, user_id=user_id) if self._uses_exact_clients() else None
            with self._metadata_lock:
                previous, release_previous = self._bind_locked(
                    owner_id,
                    sandbox_id,
                    key,
                    release_on_last=release_on_last,
                    storage_candidate=token,
                    client=client,
                )
            if release_previous and previous is not None:
                await run_sync_lifecycle_operation(
                    self._release_if_idle,
                    previous.sandbox_id,
                    previous.client,
                )

    def acquire(
        self,
        owner_id: str,
        thread_id: str,
        *,
        user_id: str,
        release_on_last: bool = True,
    ) -> str:
        """Acquire and bind a sandbox, idempotently for one execution owner."""
        key = self._thread_key(thread_id, user_id)
        with self._serializer.hold(key):
            existing_sandbox_id = self._active_owner_binding(
                owner_id,
                key,
                release_on_last=release_on_last,
            )
            if existing_sandbox_id is not None:
                return existing_sandbox_id
            return self._acquire_and_bind(
                owner_id,
                thread_id,
                user_id,
                key,
                release_on_last=release_on_last,
            )

    def reuse_or_acquire(
        self,
        owner_id: str,
        sandbox_id: str,
        *,
        thread_id: str,
        user_id: str,
        release_on_last: bool = True,
        acquire_release_on_last: bool = True,
        allow_unscoped_borrow: bool = False,
    ) -> str:
        """Atomically restore a scoped sandbox or acquire a replacement.

        Ordinary checkpoint ids must match ``user_id`` and ``thread_id``.
        Server-created fork wrappers may set ``allow_unscoped_borrow`` with
        ``release_on_last=False`` to share a parent's live client. If that
        client is gone, the replacement is owned normally unless
        ``acquire_release_on_last`` is also disabled.
        """
        key = self._thread_key(thread_id, user_id)
        with self._serializer.hold(key):
            existing_sandbox_id = self._active_owner_binding(
                owner_id,
                key,
                release_on_last=release_on_last,
                allow_unscoped_borrow=allow_unscoped_borrow,
            )
            if existing_sandbox_id is not None:
                return existing_sandbox_id

            binding = self._bind_live_client(owner_id, sandbox_id, key, release_on_last=release_on_last, allow_unscoped_borrow=allow_unscoped_borrow, validate_storage=True)
            if binding is not None:
                previous, release_previous = binding
                if release_previous and previous is not None:
                    self._release_if_idle(previous.sandbox_id, previous.client)
                return sandbox_id

            return self._acquire_and_bind(
                owner_id,
                thread_id,
                user_id,
                key,
                release_on_last=acquire_release_on_last,
            )

    async def acquire_async(
        self,
        owner_id: str,
        thread_id: str,
        *,
        user_id: str,
        release_on_last: bool = True,
    ) -> str:
        """Async acquire while preserving the provider's own async hook."""
        key = self._thread_key(thread_id, user_id)
        async with self._hold_async_acquire(key) as group:
            existing_sandbox_id = await self._active_owner_binding_async(
                owner_id,
                key,
                release_on_last=release_on_last,
            )
            if existing_sandbox_id is not None:
                return existing_sandbox_id
            return await self._acquire_and_bind_async(
                owner_id,
                thread_id,
                user_id,
                key,
                group,
                release_on_last=release_on_last,
            )

    async def reuse_or_acquire_async(
        self,
        owner_id: str,
        sandbox_id: str,
        *,
        thread_id: str,
        user_id: str,
        release_on_last: bool = True,
        acquire_release_on_last: bool = True,
        allow_unscoped_borrow: bool = False,
    ) -> str:
        """Async atomic retain-or-replace transition for a persisted sandbox."""
        key = self._thread_key(thread_id, user_id)
        async with self._hold_async_acquire(key) as group:
            existing_sandbox_id = await self._active_owner_binding_async(
                owner_id,
                key,
                release_on_last=release_on_last,
                allow_unscoped_borrow=allow_unscoped_borrow,
            )
            if existing_sandbox_id is not None:
                return existing_sandbox_id

            # Storage Spaces validate the live client's incarnation before the
            # bind, so only look for a client to validate once one exists.
            sandbox = (
                self._provider.get(sandbox_id)
                if allow_unscoped_borrow
                else self._provider.get_scoped(
                    sandbox_id,
                    thread_id=thread_id,
                    user_id=user_id,
                )
            )
            binding = None
            if sandbox is not None:
                try:
                    token = await self._validate_storage_candidate_async(sandbox_id, key, allow_unscoped_borrow=allow_unscoped_borrow)
                except SandboxClientUnavailableError:
                    pass
                else:
                    binding = self._bind_live_client(
                        owner_id,
                        sandbox_id,
                        key,
                        release_on_last=release_on_last,
                        allow_unscoped_borrow=allow_unscoped_borrow,
                        storage_candidate=token,
                        expected_client=sandbox if self._uses_exact_clients() else None,
                    )
            if binding is not None:
                previous, release_previous = binding
                if release_previous and previous is not None:
                    await run_sync_lifecycle_operation(
                        self._release_if_idle,
                        previous.sandbox_id,
                        previous.client,
                    )
                return sandbox_id

            return await self._acquire_and_bind_async(
                owner_id,
                thread_id,
                user_id,
                key,
                group,
                release_on_last=acquire_release_on_last,
            )

    def cancel(self, owner_id: str, *, reset: bool = False) -> None:
        """Stop one execution while retaining its existing sandbox holder."""
        with self._metadata_lock:
            binding = self._bindings_by_owner.get(owner_id)
        if binding is None:
            return
        with self._serializer.hold(binding.thread_key):
            with self._metadata_lock:
                if self._bindings_by_owner.get(owner_id) is not binding:
                    return
            sandbox = self._cleanup_client(binding.sandbox_id) if binding.client is not None else self._provider.get(binding.sandbox_id)
            if binding.client is not None and sandbox is not binding.client:
                return
            if sandbox is None:
                raise SandboxNotFoundError("Sandbox unavailable during cancellation", sandbox_id=binding.sandbox_id)
            cancel = getattr(sandbox, "cancel_command_scope", None)
            if callable(cancel):
                cancel(owner_id)
            if reset:
                sandbox.release_command_scope(owner_id)

    async def cancel_async(self, owner_id: str, *, reset: bool = False) -> None:
        await run_sync_lifecycle_operation(self.cancel, owner_id, reset=reset)

    def release(self, owner_id: str) -> None:
        """Release one execution and park the sandbox only after the last user."""
        with self._metadata_lock:
            binding = self._bindings_by_owner.get(owner_id)
        if binding is None:
            return

        with self._serializer.hold(binding.thread_key):
            with self._metadata_lock:
                current = self._bindings_by_owner.get(owner_id)
                if current is None or (binding.client is not None and current.client is not binding.client):
                    return
                binding = current
            sandbox = self._cleanup_client(binding.sandbox_id)
            current_client = binding.client is None or sandbox is binding.client
            try:
                if sandbox is not None and current_client:
                    sandbox.release_command_scope(owner_id)
            finally:
                # Scope cleanup still uses the client: keep the holder until
                # it drains, then atomically decide whether parking is pending.
                with self._metadata_lock:
                    binding, release_provider = self._remove_binding_locked(owner_id, request_release=current_client, current_client=sandbox)
                if release_provider:
                    assert binding is not None
                    self._release_if_idle(binding.sandbox_id, binding.client)

    async def release_async(self, owner_id: str) -> None:
        """Release a lease without blocking the caller's event loop."""
        release_task = asyncio.create_task(_release_off_loop(self.release, owner_id))
        try:
            await asyncio.shield(release_task)
        except asyncio.CancelledError as cancellation:
            # Complete lifecycle cleanup before allowing cancellation to leave
            # the agent's finally block.
            try:
                await _drain_task_after_cancellation(release_task)
            except Exception:
                logger.warning(
                    "Cancelled sandbox release failed during reconciliation",
                    exc_info=True,
                )
                raise cancellation
            raise cancellation

    def borrow_for_tool(self, owner_id: str, borrower_id: str, client: Sandbox) -> None:
        """Pin a validated graph client for one tool, without granting access."""
        with self._metadata_lock:
            binding = self._bindings_by_owner.get(owner_id)
            if binding is None or binding.sandbox_id != client.id or binding.client is not client:
                raise SandboxClientUnavailableError(client.id)
            prior = self._bindings_by_owner.get(borrower_id)
            if prior is not None and prior.client is not client:
                raise SandboxClientUnavailableError(client.id)
            self._bindings_by_owner[borrower_id] = replace(binding, release_on_last=False)
            self._owners_by_sandbox[client.id].add(borrower_id)

    def surrender_stale_tool_borrow(self, owner_id: str, borrower_id: str) -> None:
        """Allow a tool to reacquire its own sealed client, keeping siblings fenced."""
        with self._metadata_lock:
            borrowed = self._bindings_by_owner.get(borrower_id)
        if borrowed is None or self._provider.get(borrowed.sandbox_id) is borrowed.client:
            return
        with self._metadata_lock:
            parent = self._bindings_by_owner.get(owner_id)
            if self._bindings_by_owner.get(borrower_id) is not borrowed:
                return
            if parent is None or parent.client is not borrowed.client:
                # A sibling can already have dropped the graph's stale
                # binding. Leave any pending provider I/O for normal release.
                if any(key[0] == borrowed.sandbox_id for key in self._release_pending_by_sandbox):
                    return
            self._remove_binding_locked(borrower_id, request_release=False)

    def get_bound_client(self, owner_id: str, sandbox_id: str):
        """Look up only the published client held by this execution."""
        if not self._uses_exact_clients():
            return self._provider.get(sandbox_id)
        with self._metadata_lock:
            binding = self._bindings_by_owner.get(owner_id)
        if binding is None or binding.sandbox_id != sandbox_id or binding.client is None:
            return None
        if self._provider.get(sandbox_id) is not binding.client:
            return None
        with self._metadata_lock:
            return binding.client if self._bindings_by_owner.get(owner_id) is binding else None

    def binding_for(self, owner_id: str) -> str | None:
        """Return the sandbox bound to an owner; intended for diagnostics/tests."""
        with self._metadata_lock:
            binding = self._bindings_by_owner.get(owner_id)
            return binding.sandbox_id if binding is not None else None

    def close(self) -> None:
        """Stop accepting new transitions and release serializer workers."""
        self._serializer.close()


_manager_lock = threading.Lock()
_managers: dict[int, tuple[SandboxProvider, SandboxLeaseManager]] = {}


@dataclass(eq=False)
class _CleanupReservation:
    provider: SandboxProvider
    sandbox_id: str
    manager: SandboxLeaseManager
    active: bool = True


_CLEANUP_RESERVATION = ContextVar("sandbox_cleanup_reservation", default=None)


def current_cleanup_reservation(provider, sandbox_id):
    """Private host lifetime proof; copied contexts cannot extend its reservation."""
    token = _CLEANUP_RESERVATION.get()
    if not isinstance(token, _CleanupReservation) or not token.active or token.provider is not provider or token.sandbox_id != sandbox_id:
        return None
    with token.manager._metadata_lock:
        if not token.active or sandbox_id not in token.manager._cleanup_reservations or getattr(token.manager, "_cleanup_tokens", {}).get(sandbox_id) is not token:
            return None
    return token


def cleanup_unheld_sandbox(provider: SandboxProvider, sandbox_id: str, cleanup: Callable[[], None], *, defer_release: bool = True, expected_client: object | None = None) -> bool:
    """Fence failed admission cleanup against process-local holder binding.

    Callers also retain their provider acquisition serializer and check the
    exact client incarnation before destroying. Existing holders defer cleanup
    to their normal final release. The canonical manager also fences its first
    concurrent holder; metadata is never held across ownership or Docker I/O.
    """
    manager = get_sandbox_lease_manager(provider)
    exact = manager._uses_exact_clients()
    if defer_release and exact and expected_client is None:
        expected_client = manager._cleanup_client(sandbox_id)
    with manager._metadata_lock:
        if manager._owners_by_sandbox.get(sandbox_id):
            # A failed acquire never established a normal releasing owner.
            # Even a purely borrowed holder must finish the deferred cleanup.
            if defer_release and (not exact or expected_client is not None and manager._cleanup_client(sandbox_id) is expected_client):
                manager._release_pending_by_sandbox.add((sandbox_id, expected_client if exact else None))
            return False
        if sandbox_id in manager._cleanup_reservations:
            return False
        manager._cleanup_reservations.add(sandbox_id)
        proof = _CleanupReservation(provider, sandbox_id, manager)
        tokens = getattr(manager, "_cleanup_tokens", None)
        if tokens is None:
            tokens = manager._cleanup_tokens = {}
        tokens[sandbox_id] = proof
    context = _CLEANUP_RESERVATION.set(proof)
    try:
        cleanup()
        return True
    finally:
        proof.active = False
        _CLEANUP_RESERVATION.reset(context)
        with manager._metadata_lock:
            manager._cleanup_tokens.pop(sandbox_id)
            manager._cleanup_reservations.discard(sandbox_id)


def get_sandbox_lease_manager(provider: SandboxProvider) -> SandboxLeaseManager:
    """Return the process-local lease manager for this provider object.

    Provider implementations are not required to be hashable, and distinct
    instances that compare equal must not share lifecycle state. Keep a strong
    identity entry until the provider is explicitly detached; the manager
    already owns the provider strongly, so a weak-key registry would not make
    the lifecycle shorter.
    """
    provider_id = id(provider)
    with _manager_lock:
        entry = _managers.get(provider_id)
        if entry is not None and entry[0] is provider:
            return entry[1]
        manager = SandboxLeaseManager(provider)
        _managers[provider_id] = (provider, manager)
        return manager


def discard_sandbox_lease_manager(provider: SandboxProvider) -> None:
    """Forget lease metadata when a provider singleton is detached."""
    provider_id = id(provider)
    with _manager_lock:
        entry = _managers.get(provider_id)
        if entry is None or entry[0] is not provider:
            manager = None
        else:
            _, manager = _managers.pop(provider_id)
    if manager is not None:
        manager.close()


def register_sandbox_prewarm_cleanup(context: dict[str, Any]) -> None:
    """Admit prewarm only inside an unconditional async lease-release finally."""
    context[SANDBOX_PREWARM_CLEANUP_CONTEXT_KEY] = _PREWARM_CLEANUP_MARKER
    ensure_sandbox_lease_owner(context)


def sandbox_prewarm_cleanup_registered(context: Any) -> bool:
    """Do not accept a serialized caller flag as an execution cleanup boundary."""
    return isinstance(context, dict) and context.get(SANDBOX_PREWARM_CLEANUP_CONTEXT_KEY) is _PREWARM_CLEANUP_MARKER


def ensure_sandbox_lease_owner(context: Any) -> str | None:
    """Create one ephemeral owner id in a mutable runtime context."""
    if not isinstance(context, MutableMapping):
        return None
    existing = context.get(SANDBOX_LEASE_OWNER_CONTEXT_KEY)
    if isinstance(existing, str) and existing:
        return existing
    owner_id = f"agent:{uuid.uuid4()}"
    context[SANDBOX_LEASE_OWNER_CONTEXT_KEY] = owner_id
    return owner_id


def sandbox_lease_owner(context: Any) -> str | None:
    """Read an execution owner without creating one for direct tool callers."""
    if not isinstance(context, MutableMapping):
        return None
    owner_id = context.get(SANDBOX_LEASE_OWNER_CONTEXT_KEY)
    return owner_id if isinstance(owner_id, str) and owner_id else None


def sandbox_command_scope(context: Any) -> str | None:
    """Read the optional shell-session scope carried by subagent execution."""
    if not isinstance(context, MutableMapping):
        return None
    scope_id = context.get(SANDBOX_COMMAND_SCOPE_CONTEXT_KEY)
    return scope_id if isinstance(scope_id, str) and scope_id else None


def _sandbox_execution_lease(context: Any) -> tuple[str, str] | None:
    """Return a bound execution lease without initializing a provider."""
    owner_id = sandbox_lease_owner(context)
    if owner_id is None or not isinstance(context, MutableMapping):
        return None
    sandbox_id = context.get("sandbox_id")
    if not isinstance(sandbox_id, str) or not sandbox_id:
        return None
    return owner_id, sandbox_id


async def cancel_sandbox_execution_lease_async(context: Any, *, reset: bool = False) -> None:
    """Cancel only the currently bound execution; never initialize a sandbox."""
    lease = _sandbox_execution_lease(context)
    if lease is None:
        return
    from deerflow.sandbox.sandbox_provider import get_sandbox_provider

    owner_id, _sandbox_id = lease
    await get_sandbox_lease_manager(get_sandbox_provider()).cancel_async(owner_id, reset=reset)


def release_sandbox_execution_lease(context: Any) -> None:
    """Release a lead/embedded execution lease at its outer lifecycle fence."""
    lease = _sandbox_execution_lease(context)
    if lease is None:
        return

    # Import lazily so runs that never touch a sandbox do not initialize the
    # provider during terminal cleanup.
    from deerflow.sandbox.sandbox_provider import get_sandbox_provider

    owner_id, _sandbox_id = lease
    provider = get_sandbox_provider()
    get_sandbox_lease_manager(provider).release(owner_id)


async def release_sandbox_execution_lease_async(context: Any) -> None:
    """Drain speculative work before releasing the ordinary execution lease."""
    from deerflow.sandbox.prewarm import close_sandbox_prewarm_context

    if isinstance(context, dict):
        context.pop(SANDBOX_PREWARM_CLEANUP_CONTEXT_KEY, None)
    try:
        await close_sandbox_prewarm_context(context)
    finally:
        # Disabled/skipped speculation may own no lease while a later real tool
        # does. Its cleanup can re-raise cancellation after draining, or fail;
        # neither may bypass that ordinary execution's release. Do not return
        # from this finally: cancellation must survive even without a binding.
        lease = _sandbox_execution_lease(context)
        if lease is not None:
            from deerflow.sandbox.sandbox_provider import get_sandbox_provider

            owner_id, _sandbox_id = lease
            provider = get_sandbox_provider()
            await get_sandbox_lease_manager(provider).release_async(owner_id)
