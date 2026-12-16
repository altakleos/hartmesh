"""Lifetime of AIO clients used by tools outside a managed execution."""

from __future__ import annotations

import asyncio
import inspect
import threading
import uuid
from collections.abc import AsyncIterator, Iterator, MutableMapping
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager, contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from langchain_core.callbacks import manager as callback_manager
from langgraph._internal._constants import CONFIG_KEY_CALL
from langgraph.config import get_config

from deerflow.sandbox.exceptions import SandboxRuntimeError
from deerflow.sandbox.lease import SANDBOX_LEASE_OWNER_CONTEXT_KEY, SandboxLeaseManager, _abort_sandbox_commands, _release_off_loop, ensure_sandbox_lease_owner, get_sandbox_lease_manager, sandbox_lease_owner
from deerflow.sandbox.sandbox import SANDBOX_COMMAND_CALL
from deerflow.sandbox.sandbox_provider import get_initialized_execution_provider
from deerflow.sandbox.skill_view import DEFERRED_SKILL_VIEW_KEY, DeferredSkillView
from deerflow.utils.file_io import await_drained

if TYPE_CHECKING:
    from deerflow.sandbox.sandbox import Sandbox
    from deerflow.sandbox.sandbox_provider import SandboxProvider


# LangSmith finalizes a cancelled tool on the loop's default executor.
# A still-running tool-end callback must not occupy its last worker.
_callback_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="sandbox-callback")


class _DirectOwnerId(str):
    """Retain the completed ID for callers inspecting the context after exit."""

    finished = False


@dataclass
class _LeaseOwner:
    """One owner for a graph or an independently invoked middleware stack."""

    owner_id: str = field(default_factory=lambda: f"tool:{uuid.uuid4()}")
    managers: set[SandboxLeaseManager] = field(default_factory=set)
    users: int = 1
    context: Any = None

    def _last_holder(self) -> bool:
        with _owner_lock:
            self.users -= 1
            return self.users == 0 and (bool(self.managers) or self.context is not None)

    def _release(self) -> None:
        with ExitStack() as cleanup:
            # Eager acquisition can precede the first tool and even the first
            # model response. A direct graph has no outer worker to clean it up.
            if self.context is not None and sandbox_lease_owner(self.context) == self.owner_id:
                if isinstance(self.owner_id, _DirectOwnerId):
                    cleanup.callback(setattr, self.owner_id, "finished", True)
                if not self.managers and self.context.get("sandbox_id"):
                    provider = get_initialized_execution_provider()
                    if getattr(provider, "requires_instance_bound_leases", False) is True:
                        get_sandbox_lease_manager(provider).release(self.owner_id)
            for manager in self.managers:
                cleanup.callback(manager.release, self.owner_id)

    def drop(self) -> None:
        if self._last_holder():
            self._release()

    async def drop_async(self) -> None:
        if self._last_holder():
            await await_drained(_release_off_loop(self._release))


_owner_lock = threading.Lock()
_graph_owners: WeakKeyDictionary[ExitStack | AsyncExitStack, _LeaseOwner] = WeakKeyDictionary()


def _graph_stack(config: dict) -> ExitStack | AsyncExitStack | None:
    # LangGraph 1.2 exposes no middleware finalizer for model failures, graph
    # interrupts or stream close. The dispatcher references the owning Pregel
    # loop, which closes its stack on all three.
    dispatch = config.get("configurable", {}).get(CONFIG_KEY_CALL)
    schedule = getattr(dispatch, "keywords", {}).get("schedule_task")
    stack = getattr(getattr(schedule, "__self__", None), "stack", None)
    return stack if isinstance(stack, (ExitStack, AsyncExitStack)) else None


def _register(stack: ExitStack | AsyncExitStack, owner: _LeaseOwner) -> None:
    _graph_owners[stack] = owner
    if isinstance(stack, AsyncExitStack):
        stack.push_async_callback(owner.drop_async)
    else:
        stack.callback(owner.drop)


def ensure_agent_lease_owner(context: Any) -> str | None:
    """Fence owners minted by direct graphs, leaving caller-owned runs alone."""
    if not isinstance(context, MutableMapping):
        return None
    try:
        stack = _graph_stack(get_config())
    except RuntimeError:  # Standalone before_agent call outside LangGraph.
        stack = None
    if stack is None:
        return ensure_sandbox_lease_owner(context)
    with _owner_lock:
        existing = sandbox_lease_owner(context)
        if not isinstance(existing, _DirectOwnerId):
            if existing is not None:
                return existing
        elif not existing.finished:
            if (owner := _graph_owners.get(stack)) is None or owner.owner_id != existing:
                raise SandboxRuntimeError("A direct graph invocation needs its own mutable context")
            return existing
        owner_id = _DirectOwnerId(f"agent:{uuid.uuid4()}")
        context[SANDBOX_LEASE_OWNER_CONTEXT_KEY] = owner_id
        _register(stack, _LeaseOwner(owner_id=owner_id, context=context))
        return owner_id


def agent_lease_manager(provider: SandboxProvider, owner_id: str) -> SandboxLeaseManager:
    """Register the actual manager for eager acquisitions before the first tool."""
    manager = get_sandbox_lease_manager(provider)
    if isinstance(owner_id, _DirectOwnerId) and not owner_id.finished:
        stack = _graph_stack(get_config())
        with _owner_lock:
            owner = _graph_owners.get(stack) if stack is not None else None
            if owner is None or owner.owner_id != owner_id:
                raise SandboxRuntimeError("A direct graph invocation needs its own mutable context")
            owner.managers.add(manager)
    return manager


def _hold_owner(runtime: Any) -> _LeaseOwner | None:
    # Keep a separate hold per tool in case the stack starts unwinding
    # before the executor has drained.
    context = getattr(runtime, "context", None)
    stack = _graph_stack(getattr(runtime, "config", None) or {})
    if stack is None:
        existing = sandbox_lease_owner(context)
        if isinstance(existing, _DirectOwnerId) and existing.finished:
            # Standalone middleware may receive a completed graph's context.
            # Keep the caller's snapshot intact and own this invocation locally.
            return _LeaseOwner()
        return None if existing else _LeaseOwner()
    with _owner_lock:
        existing = sandbox_lease_owner(context)
        owner = _graph_owners.get(stack)
        if isinstance(existing, _DirectOwnerId) and existing.finished and owner is None:
            # A checkpoint can resume at the tools node, skipping before_agent.
            # Copies of the same completed context need independent holders
            # and skill views even when they resume the same thread.
            resumed_id = _DirectOwnerId(f"agent:{uuid.uuid4()}")
            view = context.get(DEFERRED_SKILL_VIEW_KEY)
            if isinstance(view, DeferredSkillView) and view.owner_id == existing:
                context[DEFERRED_SKILL_VIEW_KEY] = view.for_owner(resumed_id)
            context[SANDBOX_LEASE_OWNER_CONTEXT_KEY] = existing = resumed_id
            owner = _LeaseOwner(owner_id=resumed_id, context=context)
            _register(stack, owner)
        if existing and (owner is None or owner.owner_id != existing):
            if isinstance(existing, _DirectOwnerId):
                raise SandboxRuntimeError("A direct graph invocation needs its own mutable context")
            return None
        if owner is None:
            owner = _LeaseOwner()
            _register(stack, owner)
        if not owner.users:
            raise SandboxRuntimeError("Sandbox graph has already finished")
        owner.users += 1
        return owner


@dataclass
class _ToolLease:
    runtime: Any
    owner: _LeaseOwner | None
    lock: threading.Lock = field(default_factory=threading.Lock)
    clients: dict[tuple[int, str], Sandbox] = field(default_factory=dict)
    workers: set[Future[None]] = field(default_factory=set)
    waiting: set[_ExecutorWorker] = field(default_factory=set)
    skill_view: DeferredSkillView | None = None
    admissions: set[Future[None]] = field(default_factory=set)
    closed: bool = False
    borrower_id: str = field(default_factory=lambda: f"borrow:{uuid.uuid4()}")
    borrowed: set[SandboxLeaseManager] = field(default_factory=set)

    def drop(self) -> None:
        assert self.owner is not None
        with ExitStack() as cleanup:
            cleanup.callback(self.owner.drop)
            for manager in self.borrowed:
                cleanup.callback(manager.release, self.borrower_id)

    async def drop_async(self) -> None:
        assert self.owner is not None
        if self.borrowed:
            await await_drained(_release_off_loop(self.drop))
        else:
            await self.owner.drop_async()

    def bind(self, provider: SandboxProvider) -> str:
        with self.lock:
            if self.closed:
                raise SandboxRuntimeError("Sandbox tool call has already finished")
            worker = getattr(_running_worker, "current", None)
            if worker is not None and worker.lease is self:
                worker.track()
            assert self.owner is not None
            manager = get_sandbox_lease_manager(provider)
            if manager in self.borrowed and (not self.workers or worker is not None and self.workers == {worker.finished}):
                manager.surrender_stale_tool_borrow(self.owner.owner_id, self.borrower_id)
            with _owner_lock:
                self.owner.managers.add(manager)
            return self.owner.owner_id

    async def drain(self, call_id: str) -> None:
        with self.lock:
            self.closed = True
            pending = [*self.workers, *self.admissions]
        if not pending:
            return

        # A cancelled executor await does not stop its thread. Signal this
        # call's commands before waiting for any worker that used the client.
        async def finish() -> None:
            for client in self.clients.values():
                await _abort_sandbox_commands(client, call_id)
            await asyncio.gather(*(asyncio.wrap_future(done) for done in pending))

        await await_drained(finish())


_lease: ContextVar[_ToolLease | None] = ContextVar("sandbox_tool_lease", default=None)


@contextmanager
def tool_admission(runtime: Any) -> Iterator[None]:
    """Drain acquisition and validation even if a sibling fails or the caller is cancelled."""
    lease = _lease.get()
    if lease is None or lease.owner is None or lease.runtime is not runtime:
        yield
        return
    done: Future[None] = Future()
    with lease.lock:
        if lease.closed:
            raise SandboxRuntimeError("Sandbox tool call has already finished")
        lease.admissions.add(done)
    try:
        yield
    finally:
        done.set_result(None)
        with lease.lock:
            lease.admissions.discard(done)


def tool_lease_owner(runtime: Any, provider: SandboxProvider) -> str | None:
    owner = sandbox_lease_owner(runtime.context)
    lease = _lease.get()
    if lease is not None and lease.owner is not None and lease.runtime is runtime:
        # Graph-created IDs have no outer cleanup on model failure or stream
        # close. A standalone invocation reusing a finished ID also needs its
        # own cleanup. Both apply to local and remote providers alike.
        if isinstance(owner, _DirectOwnerId) or getattr(provider, "requires_instance_bound_leases", False) is True:
            return lease.bind(provider)
    return owner


def tool_skill_view(runtime: Any, view: DeferredSkillView) -> DeferredSkillView:
    """Use the standalone holder for a finished graph's isolated skill view."""
    lease = _lease.get()
    if lease is None or lease.runtime is not runtime or lease.owner is None or not isinstance(view.owner_id, _DirectOwnerId) or not view.owner_id.finished:
        return view
    with lease.lock:
        if lease.skill_view is None:
            lease.skill_view = view.for_owner(lease.owner.owner_id)
        return lease.skill_view


def tool_owns_binding(provider: SandboxProvider, owner_id: str | None) -> bool:
    """A failed post-acquire check cannot release a sibling tool's binding."""
    lease = _lease.get()
    if lease is None or lease.owner is None or lease.owner.owner_id != owner_id:
        return False
    manager = get_sandbox_lease_manager(provider)
    with _owner_lock:
        return manager in lease.owner.managers


def record_tool_client(runtime: Any, provider: SandboxProvider, sandbox: Sandbox) -> Sandbox:
    """Keep the admitted producer, even if its logical ID is later reused."""
    lease = _lease.get()
    if lease is None or lease.runtime is not runtime:
        return sandbox
    exact = getattr(provider, "requires_instance_bound_leases", False) is True
    # Every client this scope can release must drain its workers. Only
    # instance-bound providers additionally pin a specific borrowed client.
    if exact or (lease.owner is not None and tool_owns_binding(provider, lease.owner.owner_id)):
        with lease.lock:
            if lease.closed:
                raise SandboxRuntimeError("Sandbox tool call has already finished")
            if exact and lease.owner is not None:
                manager = get_sandbox_lease_manager(provider)
                manager.borrow_for_tool(lease.owner.owner_id, lease.borrower_id, sandbox)
                lease.borrowed.add(manager)
            # A worker may be waiting for its first client on a queue.
            # Enroll it before publishing that client to the tool.
            for worker in lease.waiting:
                worker.track()
            lease.waiting.clear()
            lease.clients[id(provider), sandbox.id] = sandbox
    return sandbox


def sandbox_for_tool_result(runtime: Any, provider: SandboxProvider, sandbox_id: str) -> Sandbox | None:
    if getattr(provider, "requires_instance_bound_leases", False) is not True:
        return provider.get(sandbox_id)
    lease = _lease.get()
    if lease is not None and lease.runtime is runtime:
        with lease.lock:
            return lease.clients.get((id(provider), sandbox_id))
    return None


@dataclass(slots=True, eq=False)
class _ExecutorWorker:
    lease: _ToolLease
    terminal_callback: bool
    finished: Future[None] | None = None

    def track(self) -> None:
        # Caller holds the lease lock.
        if self.finished is None:
            self.finished = Future()
            self.lease.workers.add(self.finished)

    def run(self, function, *args):
        # A coroutine can hand a previously acquired client to a worker
        # without calling bind() again inside that thread.
        with self.lease.lock:
            if not self.terminal_callback:
                if self.lease.clients:
                    if self.lease.closed:
                        raise SandboxRuntimeError("Sandbox tool call has already finished")
                    self.track()
                else:
                    self.lease.waiting.add(self)
        previous = getattr(_running_worker, "current", None)
        _running_worker.current = self
        try:
            return function(*args)
        finally:
            _running_worker.current = previous
            with self.lease.lock:
                self.lease.waiting.discard(self)
                if self.finished is not None:
                    self.lease.workers.discard(self.finished)
            if self.finished is not None:
                self.finished.set_result(None)


# LangChain itself copies ContextVars inside the submitted callable. Use a
# thread-local for the lifetime of the work item enclosing that context.
_running_worker = threading.local()


def _in_terminal_callback() -> bool:
    """Only exempt a known LangChain tool-end/error observer from implicit borrowing.

    Middleware, native tools and observers can submit work in the very same
    runnable context. LangChain dispatches both inline and concurrent callbacks
    through the same coroutine. If that hook changes, drain conservatively.
    An explicit acquisition in the worker always enrolls it via bind().
    """
    dispatch = getattr(callback_manager, "_ahandle_event_for_handler", None)
    code = getattr(dispatch, "__code__", None)
    if code is None:
        return False
    frame = inspect.currentframe()
    try:
        while frame is not None:
            if frame.f_code is code:
                return frame.f_locals.get("event_name") in ("on_tool_end", "on_tool_error")
            frame = frame.f_back
        return False
    finally:
        del frame


class _ExecutorSubmissions:
    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.submit = loop.run_in_executor
        self.previous_override = vars(loop).get("run_in_executor")
        self.users = 0

    def __call__(self, executor, func, *args):
        lease = _lease.get()
        if lease is None or lease.owner is None or executor is not None and not isinstance(executor, ThreadPoolExecutor):
            return self.submit(executor, func, *args)
        # Bare run_in_executor does not propagate the submitting context.
        # Keep the original authorization, lease and command scope in this
        # task's thread work even when the tool supplies no context wrapper.
        terminal = _in_terminal_callback()
        if terminal and executor is None:
            executor = _callback_pool
        return self.submit(executor, _ExecutorWorker(lease, terminal).run, copy_context().run, func, *args)


@contextmanager
def _observe_executor() -> Iterator[None]:
    """Track the real worker boundary even when a tool overrides its async entry.

    Concurrent calls on the loop share one interceptor. ContextVars restrict
    it to this tool's submissions, including helpers that receive an already bound client.
    """
    loop = asyncio.get_running_loop()
    observer = loop.run_in_executor
    if not isinstance(observer, _ExecutorSubmissions):
        observer = _ExecutorSubmissions(loop)
        loop.run_in_executor = observer
    observer.users += 1
    try:
        yield
    finally:
        observer.users -= 1
        if observer.users == 0 and loop.run_in_executor is observer:
            if observer.previous_override is None:
                del loop.run_in_executor
            else:
                loop.run_in_executor = observer.previous_override


@contextmanager
def _scope(runtime: Any) -> Iterator[_ToolLease | None]:
    # Only the outer wrapper cleans up. The budget wrapper surrounds the
    # sandbox middleware and needs its client through output publication.
    current = _lease.get()
    if runtime is None or (current is not None and current.runtime is runtime):
        yield None
        return
    owner = _hold_owner(runtime)
    lease = _ToolLease(runtime, owner)
    token = _lease.set(lease)
    try:
        yield lease
    finally:
        with lease.lock:
            lease.closed = True
        _lease.reset(token)


@contextmanager
def sandbox_tool_lease_scope(runtime: Any) -> Iterator[None]:
    with _scope(runtime) as lease:
        try:
            yield
        finally:
            if lease is not None and lease.owner is not None:
                lease.drop()


@asynccontextmanager
async def sandbox_tool_lease_scope_async(runtime: Any) -> AsyncIterator[None]:
    with _scope(runtime) as lease:
        if lease is None or lease.owner is None:
            yield
            return
        call_id = uuid.uuid4().hex
        token = SANDBOX_COMMAND_CALL.set(call_id)
        try:
            with _observe_executor():
                yield
        finally:
            SANDBOX_COMMAND_CALL.reset(token)
            # Another tool on this loop can still have the observer installed.
            # Cleanup must never enroll its own abort and release as tool work.
            cleanup = _lease.set(None)
            try:
                try:
                    await lease.drain(call_id)
                finally:
                    await lease.drop_async()
            finally:
                _lease.reset(cleanup)
