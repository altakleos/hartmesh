"""Bind one existing run to its qualified home environment, without fake users."""

import asyncio
import logging
import shlex
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from uuid import uuid4

import httpx

from deerflow.access import synths as agent_access
from deerflow.agent_instances.contract import RESIDENT_INTERRUPTED, SANDBOX_OUTCOME_UNVERIFIED, AgentDenied, AgentLifecycleChanged, ExecutionUnavailable, NotOwner, Ownerless, Refusal
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, AgentExecution
from deerflow.runtime.turn_phases import TurnPhase, phase_span
from deerflow.sandbox.acquisition_stop import stoppable_acquisition
from deerflow.sandbox.exceptions import SandboxCapacityExceededError
from deerflow.sandbox.sandbox_provider import SandboxProvider
from deerflow.spaces.attachments import ResourceMount, SpaceAttachments
from deerflow.spaces.facade import storage_actor_scope
from deerflow.utils.file_io import await_drained, run_file_io

logger = logging.getLogger(__name__)


@dataclass
class ExecutionEnvironment:
    execution: AgentExecution
    provider: SandboxProvider | None = None
    attachment_id: str | None = None
    recycle_required: bool = False
    bound_batch_items: object | None = None
    run_record: object | None = None
    network_answer: object | None = None
    defer_sandbox: bool = False
    # Where the files this conversation had before each had a folder of its own lie now, by their old names.
    earlier_files: dict[str, str] = field(default_factory=dict)
    synth_start: Callable[[], Callable[[], None]] | None = None


_environment = ContextVar("agent_execution_environment", default=None)


def current_environment():
    return _environment.get()


async def admit_storage(agents, instance, call, *, wait=False):
    """Translate run-start storage facts without locks or physical effects."""
    from deerflow.agent_instances.contract import ResidentFilesBusy, ResidentStartFailed, ResidentStartingElsewhere
    from deerflow.spaces.attachments import AttachmentPending
    from deerflow.spaces.backings import BackingUnavailable
    from deerflow.spaces.service import SpaceOperationPending

    try:
        return await call()
    except SpaceOperationPending as exc:
        raise ResidentFilesBusy(instance.name, cause=exc.cause) from exc
    except BackingUnavailable as exc:
        state = await agents.execution_probe(instance.id) if agents.execution_probe is not None else None
        raise ExecutionUnavailable(getattr(state, "reason", None) or "space-unverified") from exc
    except AttachmentPending as exc:
        current = await agents.files.attachments.unfenced(instance.home_id)
        refusal = ResidentStartFailed if getattr(current, "phase", None) == "fence_pending" else ResidentStartingElsewhere
        raise refusal(instance.name) from exc


def _sandbox_identity(execution, environment):
    if environment is None:
        return None, None
    if environment.execution is not execution:
        raise AgentDenied("The sandbox environment belongs to another execution")
    sandbox = getattr(getattr(environment, "provider", None), "sandbox", None)
    captured = getattr(environment, "attachment_id", None)
    client_id = getattr(sandbox, "id", None)
    if captured is not None and client_id is not None and captured != client_id:
        raise AgentDenied("The sandbox client does not match its captured attachment")
    return sandbox, captured or client_id


async def require_live_sandbox(execution, environment) -> None:
    residents = getattr(execution.authority.instances, "residents", None)
    if residents is None:
        return
    sandbox, attachment_id = _sandbox_identity(execution, environment)
    record = getattr(environment, "run_record", None)
    if record is not None:
        await residents.run_manager.check_operator_stop(record, execution.instance.id)
    if attachment_id is None:
        return
    reason = await residents.attachments.fence_reason(attachment_id)
    if reason is None:
        if not (getattr(sandbox, "execution_outcome_uncertain", False) or getattr(sandbox, "requires_container_recycle", False)):
            return
        state = await residents.attachments.container_state(attachment_id)
        if state == "running":
            return
        if state == "gone":
            async with residents.entry(execution.instance).lock:
                if await residents.attachments.container_state(attachment_id) == "gone":
                    await residents.attachments.contain_host(attachment_id, "container-absent")
        reason = await residents.attachments.fence_reason(attachment_id)
    if getattr(sandbox, "command_outcome_uncertain", False):
        raise ExecutionUnavailable(SANDBOX_OUTCOME_UNVERIFIED)
    if reason is not None:
        raise AgentDenied("The sandbox of this run was closed (" + reason + ")")
    raise ExecutionUnavailable("space-unverified")


async def run_error(execution, record, exc: BaseException) -> dict:
    """Map host facts without mutating the winning run outcome."""
    from deerflow.agent_instances.network_answers import NetworkRequestExpired, require_original

    environment = current_environment()
    answer = getattr(environment, "network_answer", None)
    if answer is not None and not answer.submitted and not answer.applied and not answer.replay:
        try:
            await require_original(execution, answer.sandbox_id)
        except NetworkRequestExpired as expired:
            return {"name": type(expired).__name__, "reason": expired.reason, "stop_reason": expired.reason, "refusal": expired}
        except Exception:
            pass
    plain = {"name": type(exc).__name__, "reason": None, "stop_reason": None}
    if isinstance(exc, Refusal):
        return {"name": type(exc).__name__, "reason": exc.reason, "stop_reason": exc.reason}
    if isinstance(exc, SandboxCapacityExceededError):
        plain["stop_reason"] = "sandbox_capacity_exceeded"
    if execution is None:
        return plain
    try:
        sandbox, attachment_id = _sandbox_identity(execution, environment)
        changed = isinstance(exc, AgentLifecycleChanged) and exc.sandbox_identity is execution._sandbox_identity
        residents = getattr(execution.authority.instances, "residents", None)
        reason = await residents.attachments.fence_reason(attachment_id) if attachment_id is not None and residents is not None else None
        if reason is None and changed:
            reason = "lifecycle"
        if reason is not None:
            if getattr(sandbox, "command_outcome_uncertain", False):
                refusal = ExecutionUnavailable(SANDBOX_OUTCOME_UNVERIFIED)
                return {"name": type(refusal).__name__, "reason": refusal.reason, "stop_reason": refusal.reason, "refusal": refusal}
            return {"name": RESIDENT_INTERRUPTED, "reason": reason, "stop_reason": None}
    except Exception:
        logger.warning("Sandbox error diagnostics unavailable for run %s", record.run_id, exc_info=True)
    from deerflow.spaces.service import SpaceOperationPending

    if isinstance(exc, SpaceOperationPending):
        return {"name": "ResidentFilesBusy", "reason": "storage-busy", "stop_reason": "storage-busy", "cause": exc.cause}
    return plain


async def complete_environment(execution, environment, run_manager, record):
    """Own SDK closure, Work settlement and unavoidable resident completion."""
    from deerflow.agent_instances.work import UNRESOLVED

    residents = execution.authority.instances.residents

    async def perform():
        cleanup_settled = not getattr(environment, "recycle_required", False)
        provider = getattr(environment, "provider", None)
        if isinstance(provider, InstanceSandboxProvider) and provider.binding is not None:
            await provider.binding.finish()
        sandbox = getattr(provider, "sandbox", None)
        attachment_id = getattr(environment, "attachment_id", None) or getattr(sandbox, "id", None)
        attempt_status = None

        def confirmed():
            if sandbox is None:
                return attachment_id is None
            return not (getattr(sandbox, "requires_container_recycle", True) or getattr(sandbox, "execution_outcome_uncertain", True))

        try:
            if provider is not None:
                try:
                    cleanup_settled = cleanup_settled and confirmed()
                    await await_drained(run_file_io(provider.close))
                    cleanup_settled = cleanup_settled and confirmed()
                except (Exception, asyncio.CancelledError):
                    cleanup_settled = False
                    logger.warning("SDK cleanup remains unconfirmed for run %s", record.run_id, exc_info=True)
        finally:
            try:
                if execution.work is not None:
                    settled = False
                    try:
                        stored = await run_manager._store.get(record.run_id, user_id=record.user_id) if run_manager._store is not None else None
                        fenced = attachment_id is not None and await residents.attachments.fence_reason(attachment_id) is not None
                        settled = bool(cleanup_settled and not fenced and execution.work.owned_cleanup_confirmed and stored and stored.get("status") == record.status.value and stored.get("stop_reason") != "orphan_recovered")
                    except (Exception, asyncio.CancelledError):
                        logger.warning("Work cleanup diagnostics unavailable for run %s", record.run_id, exc_info=True)
                    try:
                        attempt_status = await execution.work.finish(execution, record, settled=settled)
                    except (Exception, asyncio.CancelledError):
                        attempt_status = "uncertain"
                        logger.warning("Work settlement remains pending for run %s", record.run_id, exc_info=True)
            finally:
                await residents.run_ended(
                    execution.instance.id, execution.instance.home_id, record.run_id, attachment_id, recycle=not cleanup_settled or attempt_status in UNRESOLVED, attempt_id=execution.work.attempt_id if execution.work is not None else None
                )

    try:
        await await_drained(perform())
    except (Exception, asyncio.CancelledError):
        # Completion cannot replace the worker's original result or exception.
        logger.warning("Resident completion drained with an error for run %s", record.run_id, exc_info=True)


@contextmanager
def helper_sandbox_scope(execution):
    """Carry the same sandbox and attachment into the restricted helper scope."""
    parent = current_environment()
    if execution is None or parent is None or execution is parent.execution:
        yield
        return
    if execution.connection_origin is not None or execution._sandbox_identity is not parent.execution._sandbox_identity:
        raise AgentDenied("The helper sandbox belongs to another execution")
    with execution_scope(execution) as child:
        child.run_record = parent.run_record
        child.attachment_id = parent.attachment_id
        child.synth_start = parent.synth_start
        child.recycle_required = parent.recycle_required
        provider = parent.provider
        if provider is not None:
            if not isinstance(provider, InstanceSandboxProvider) or provider.execution is not parent.execution:
                raise AgentDenied("The helper cannot use this sandbox provider")
            child.provider = InstanceSandboxProvider(execution, provider.sandbox, app_config=provider.app_config, skill_revision=provider.skill_revision, baseline=provider.baseline, binding=provider.binding)
        try:
            yield
        finally:
            if child.recycle_required:
                parent.recycle_required = True


@contextmanager
def execution_scope(execution):
    if not isinstance(execution, AgentExecution):
        yield None
        return
    environment = ExecutionEnvironment(execution)
    token = _environment.set(environment)
    try:
        from deerflow.agent_instances.public_skills import public_skill_scope
        from deerflow.agents.memory.manager import memory_execution_scope

        with storage_actor_scope(execution.instance.principal), public_skill_scope(), memory_execution_scope(execution):
            yield environment
    finally:
        from deerflow.agent_instances.memory import finish_execution_memory

        finish_execution_memory(execution)
        _environment.reset(token)


def requester_can_manage(context: Mapping[str, object] | None) -> bool | None:
    execution = context.get(AGENT_EXECUTION_CONTEXT_KEY) if isinstance(context, Mapping) else None
    if not isinstance(execution, AgentExecution):
        return None
    return agent_access.manages(getattr(execution.instance, "access", None))


def network_card_allowed(context: Mapping[str, object] | None) -> bool | None:
    manage = requester_can_manage(context)
    if manage is None:
        return None
    return manage and context[AGENT_EXECUTION_CONTEXT_KEY].work is None


def check_network_decision(context: Mapping[str, object] | None, decision: str) -> None:
    allowed = network_card_allowed(context)
    if allowed is None or decision == "deny":
        return
    execution = context[AGENT_EXECUTION_CONTEXT_KEY]
    instance = execution.instance
    # The run began for its owner; a hand-over or a change of owner since then is read here.
    owner_id = execution.owner_now_sync() if allowed and decision != "allow_sandbox" else instance.owner_id
    if decision == "allow_sandbox" or not allowed or not agent_access.owner_matches(owner_id, instance.owner_id):
        raise Ownerless(instance.name) if owner_id is None else NotOwner(instance.name, owner_id)


def network_denial_artifact(provider, sandbox_id: str, result):
    """Acknowledge the claimed denial and copy only the tool's own result."""
    from langchain_core.messages import ToolMessage
    from langgraph.types import Command

    events = provider.consume_network_policy_events(sandbox_id)
    if not events or not isinstance(events[0], Mapping):
        return result
    event = events[0]
    request_id, host, port = (event.get(key) for key in ("request_id", "host", "port"))
    if not isinstance(request_id, str) or not isinstance(host, str) or type(port) is not int:
        return result
    if not provider.decide_network_policy_request(sandbox_id, request_id, "deny"):
        logger.warning("Sandbox network denial acknowledgement failed")

    def marked(message):
        artifact = dict(message.artifact) if isinstance(message.artifact, Mapping) else {}
        artifact["sandbox_network_denied"] = {"host": host, "port": port}
        return message.model_copy(update={"artifact": artifact})

    if isinstance(result, ToolMessage):
        return marked(result)
    if isinstance(result, Command) and isinstance(result.update, dict):
        messages = result.update.get("messages")
        if isinstance(messages, (list, tuple)):
            for index in range(len(messages) - 1, -1, -1):
                if isinstance(messages[index], ToolMessage):
                    copied = list(messages)
                    copied[index] = marked(copied[index])
                    return replace(result, update={**result.update, "messages": copied})
    return result


class InstanceSandboxProvider(SandboxProvider):
    """One run's client; storage owns the resident container and its retirement."""

    uses_thread_data_mounts = False
    needs_upload_permission_adjustment = False

    def __init__(self, execution, sandbox, *, app_config=None, skill_revision=None, baseline=None, binding=None):
        self.execution, self._sandbox = execution, sandbox
        self.binding = binding
        self.state_published = threading.Lock()
        self.app_config, self.skill_revision = app_config, skill_revision
        self.baseline = baseline

    @property
    def sandbox(self):
        return self.binding.sandbox if self.binding is not None else self._sandbox

    def sandbox_network_mode(self):
        return self.baseline.sandbox_network_mode() if self.baseline is not None else super().sandbox_network_mode()

    def sandbox_network_temporary_grant_ttl(self):
        return self.baseline.sandbox_network_temporary_grant_ttl() if self.baseline is not None else super().sandbox_network_temporary_grant_ttl()

    def consume_network_policy_events(self, sandbox_id):
        if self.baseline is None or self.get(sandbox_id) is None:
            return []
        return self.baseline.consume_network_policy_events(sandbox_id)

    def deny_pending_network_policy_events(self, sandbox_id):
        if self.baseline is None or self.get(sandbox_id) is None:
            return False
        return self.baseline.deny_pending_network_policy_events(sandbox_id)

    def network_policy_request_pending(self, sandbox_id, request_id):
        if self.baseline is None or self.get(sandbox_id) is None:
            return False
        if self._uses_resident_relay():
            return self.resident_network_decision(sandbox_id, request_id, "deny", action="inspect") == "pending"
        return self.baseline.network_policy_request_pending(sandbox_id, request_id)

    def _uses_resident_relay(self):
        from deerflow.community.aio_sandbox.aio_sandbox_provider import AioSandboxProvider

        return isinstance(self.baseline, AioSandboxProvider)

    def resident_network_decision(self, sandbox_id, request_id, decision, *, action):
        """Caller owns card and requester checks, including authority to retire."""
        if self.baseline is None or self.get(sandbox_id) is None:
            raise RuntimeError("The original sandbox is unavailable")
        return self.baseline.resident_network_decision(sandbox_id, request_id, decision, action=action)

    def decide_network_policy_request(self, sandbox_id, request_id, decision):
        if self.baseline is None or self.get(sandbox_id) is None:
            return False
        if self._uses_resident_relay():
            try:
                return self.resident_network_decision(sandbox_id, request_id, decision, action="apply") in {"applied", "confirmed"}
            except (RuntimeError, ValueError):
                return False
        return self.baseline.decide_network_policy_request(sandbox_id, request_id, decision)

    def acquire(self, thread_id=None, *, user_id=None):
        self.execution.validate_sync()
        if thread_id != self.execution.thread_id:
            raise AgentDenied("An instance environment cannot be reused by another conversation")
        return self.binding.acquire_sync() if self.binding is not None else self.sandbox.id

    async def acquire_async(self, thread_id=None, *, user_id=None):
        await self.execution.validate()
        if thread_id != self.execution.thread_id:
            raise AgentDenied("An instance environment cannot be reused by another conversation")
        return await self.binding.acquire() if self.binding is not None else self.sandbox.id

    def get(self, sandbox_id):
        if self.binding is not None and self.binding.closed:
            return None
        sandbox = self.sandbox
        return sandbox if sandbox is not None and sandbox_id == sandbox.id else None

    def get_scoped(self, sandbox_id, *, thread_id, user_id):
        return self.get(sandbox_id) if thread_id == self.execution.thread_id else None

    def release(self, sandbox_id):
        # Leases close execution-scoped shells through SandboxLeaseManager.
        # Ordinary completion cannot retire or replace a storage writer.
        pass

    def close(self):
        try:
            if self.binding is not None:
                self.binding.closed = True
                self.binding.capture = None
            if self.sandbox is not None:
                self.sandbox.close()
        finally:
            # A run's provider is never reused. Its lease manager would otherwise
            # keep it, and a serializer thread, for the life of the process.
            from deerflow.sandbox.lease import discard_sandbox_lease_manager

            discard_sandbox_lease_manager(self)


def instance_tools(tools, *, batch_mode=None):
    """Keep supported native/public tools; withhold private integration surfaces."""
    builtin_modules = {
        "deerflow.sandbox.tools",
        "deerflow.tools.conversation",
        "deerflow.tools.builtins.clarification_tool",
        "deerflow.tools.builtins.present_file_tool",
        "deerflow.tools.builtins.task_tool",
        "deerflow.tools.builtins.view_image_tool",
    }
    public_providers = {"tavily", "sofya", "jina_ai", "unbrowse", "firecrawl", "image_search", "brave", "ddg_search", "exa", "searxng", "serper", "serply", "tencent_wsa", "direct_fetch"}
    from deerflow.tools.builtins.batch_task_tool import native_batch_tool_names

    retained = []
    for tool in tools:
        function = getattr(tool, "coroutine", None) or getattr(tool, "func", None)
        module = getattr(function, "__module__", "")
        parts = module.split(".")
        if module in builtin_modules or (parts[:2] == ["deerflow", "community"] and len(parts) > 2 and parts[2] in public_providers):
            retained.append(tool)
        elif batch_mode in ("submit", "results") and native_batch_tool_names((tool,)):
            if batch_mode == "submit" or tool.name in ("batch_status", "read_batch_result"):
                retained.append(tool)
    return retained


async def qualified_attachments(files, *, baseline_provider=None):
    """Resolve the existing qualified host adapter independently of a first chat."""
    from deerflow.community.aio_sandbox.aio_sandbox_provider import AioSandboxProvider
    from deerflow.community.aio_sandbox.local_backend import LocalContainerBackend
    from deerflow.spaces.docker import DockerStorageAdapter, StorageAdapterUnsupported, StorageHostUnqualified
    from deerflow.spaces.runtime_owner import StorageRuntimeUnavailable

    owner = getattr(files, "_pool_runtime_owner", None)
    if getattr(files, "_managed_runtime_required", False):
        if owner is None:
            raise StorageHostUnqualified("Managed storage requires its owning Gateway lifetime")
        if baseline_provider is None:
            from deerflow.sandbox.sandbox_provider import get_baseline_sandbox_provider

            baseline_provider = await await_drained(run_file_io(owner.resolve_provider, get_baseline_sandbox_provider))
        else:
            await await_drained(run_file_io(owner.assert_provider, baseline_provider))
    elif baseline_provider is None:
        # Resolve before installing the run provider, so no ambient requester
        # environment can ever become the instance's fallback.
        from deerflow.sandbox.sandbox_provider import get_initialized_sandbox_provider

        baseline_provider = get_initialized_sandbox_provider()
        if baseline_provider is None:
            # The explicit baseline getter skips only this host scope; it
            # still constructs the configured provider through its usual ABI.
            from deerflow.sandbox.sandbox_provider import get_baseline_sandbox_provider

            baseline_provider = await await_drained(run_file_io(get_baseline_sandbox_provider))
    if not isinstance(baseline_provider, AioSandboxProvider) or not isinstance(baseline_provider._backend, LocalContainerBackend):
        raise StorageHostUnqualified("Instance execution requires qualified direct-host Docker AIO storage")
    if owner is not None:
        from deerflow.spaces.chat_bridge import get_chat_storage_host

        host = get_chat_storage_host()
        admission = getattr(host, "admission", None)
        if admission is not None:
            if host.pool_runtime_owner is not owner or baseline_provider._storage_host() is not host:
                raise StorageHostUnqualified("Managed execution lifecycle belongs to another owning host")
            baseline_provider._bind_runtime_admission(admission)
    if getattr(files, "inventory_path", None) is None:
        raise StorageHostUnqualified("Native execution requires a configured inventory path")
    if owner is not None:
        baseline_provider._managed_runtime_required = True
        baseline_provider._pool_runtime_owner = owner
        baseline_provider._backend._runtime_runner = owner.run
        baseline_provider._backend._managed_native_required = True
    lock = getattr(files, "_qualification_lock", None)
    if lock is None:
        lock = files._qualification_lock = asyncio.Lock()
    async with lock:
        previous = getattr(baseline_provider, "_native_creation", None)
        try:
            mounts = getattr(files, "attachments", None)
            adapter = getattr(files, "_qualified_adapter", None)
            if adapter is None:
                adapter = await await_drained(run_file_io(DockerStorageAdapter.from_local_backend, baseline_provider._backend, pool=Path(files.inventory_path).parent, clean_probe=mounts is None))
            else:
                if mounts is None or mounts.provider is not adapter or getattr(files, "_qualified_backend", None) is not baseline_provider._backend:
                    raise StorageHostUnqualified("Cached storage adapter lost its exact provider binding")
                await await_drained(run_file_io(adapter._same_host))
            if mounts is None:
                mounts = SpaceAttachments(files, adapter)
            elif mounts.provider.host_id != adapter.host_id:
                raise StorageAdapterUnsupported("The home attachment belongs to another qualified host")
            if owner is not None and mounts.provider is not adapter:
                raise StorageRuntimeUnavailable("Attachment qualification cannot replace its retained adapter")
            # The adapter's physical probe already succeeded. Retain these
            # exact objects even if the later journal installation fails.
            files.attachments = mounts
            files._qualified_adapter = adapter
            files._qualified_backend = baseline_provider._backend
            if owner is not None:
                evidence = await await_drained(run_file_io(owner.qualify_native_evidence, baseline_provider, daemon_id=adapter.host_id))
                await await_drained(run_file_io(baseline_provider._install_native_creation, evidence, adapter))
                from deerflow.spaces.resident_containment import NativeResidentContainmentScopes

                containment = getattr(adapter, "_containment_scope", None)
                if containment is None:
                    adapter._containment_scope = NativeResidentContainmentScopes(provider=baseline_provider, files=files, adapter=adapter)
                elif not isinstance(containment, NativeResidentContainmentScopes) or (containment.provider is not baseline_provider or containment.files is not files or containment.adapter is not adapter):
                    raise StorageRuntimeUnavailable("Resident containment cannot replace another retained lifetime")
                await await_drained(run_file_io(owner.assert_provider, baseline_provider))
                await await_drained(run_file_io(baseline_provider._reconcile_orphans))
            files.attachments = mounts
            files._qualified_adapter = mounts.provider
            files._qualified_backend = baseline_provider._backend
            return baseline_provider, mounts
        except BaseException as exc:
            from deerflow.community.aio_sandbox.native_creation import NativeCreateBridge

            bridge = getattr(baseline_provider, "_native_creation", None)
            if isinstance(bridge, NativeCreateBridge):
                bridge.invalidate()
            if isinstance(previous, NativeCreateBridge) and isinstance(exc, StorageAdapterUnsupported):
                raise StorageRuntimeUnavailable("Previously qualified native runtime is unavailable; its evidence and provider are retained") from exc
            raise


async def prepare_environment(execution, *, baseline_provider=None, app_config=None, run_id=None):
    from deerflow.agent_instances.earlier_files import of_conversation

    residents = getattr(execution.authority.instances, "residents", None)
    environment = current_environment()
    if residents is None:
        client = await _prepare_environment_legacy(execution, baseline_provider=baseline_provider, app_config=app_config)
        if environment is not None:
            environment.earlier_files = await of_conversation(execution)
        return client
    if environment is None or environment.execution is not execution:
        raise AgentDenied("Instance preparation requires its exact host environment")
    environment.earlier_files = await of_conversation(execution)
    if environment.defer_sandbox:
        from deerflow.agent_instances.first_tool import FirstTool
        from deerflow.agent_instances.presentation import prepare_outputs
        from deerflow.agent_instances.public_skills import capture_public_skills
        from deerflow.config.app_config import get_app_config

        app_config = app_config or await await_drained(run_file_io(get_app_config))
        await await_drained(prepare_outputs(execution))
        capture = await await_drained(run_file_io(capture_public_skills, execution.definition, app_config))
        binding = FirstTool(environment, residents, capture, app_config, run_id)
        root = "/mnt/spaces/home/.agent-skill-packages/" + capture.revision
        scoped = app_config.model_copy(update={"skills": app_config.skills.model_copy(update={"container_path": root})})
        return InstanceSandboxProvider(execution, None, app_config=scoped, skill_revision=capture.revision, baseline=residents.provider, binding=binding)

    from deerflow.agent_instances.resident_preparation import prepare_resident

    # Publish the client inside the owned operation. Cancellation drains that
    # operation but discards its return value; completion still needs its client.
    # Its wait for a free slot comes before any effect and ends at the Stop.
    with stoppable_acquisition() as stop:
        return await await_drained(prepare_resident(execution, environment, residents, baseline_provider=baseline_provider, app_config=app_config, run_id=run_id), on_cancel=stop)


async def _prepare_environment_legacy(execution, *, baseline_provider=None, app_config=None):
    await execution.authority.validate(execution)
    from deerflow.agent_instances.public_skills import capture_public_skills
    from deerflow.config.app_config import get_app_config

    app_config = app_config or await await_drained(run_file_io(get_app_config))
    capture = await await_drained(run_file_io(capture_public_skills, execution.definition, app_config))
    baseline_provider, mounts = await qualified_attachments(execution.authority.instances.files, baseline_provider=baseline_provider)
    resources = [ResourceMount(execution.instance.home_id, execution.home_generation, "home", writable=True)]
    attached = await mounts.resume(actor=execution.instance.principal, resources=resources)
    if attached is None:
        with phase_span(TurnPhase.SANDBOX_CREATE):
            attached = await mounts.attach(actor=execution.instance.principal, incarnation=uuid4().hex, resources=resources)
    return await _prepare_client(execution, baseline_provider, attached, capture, app_config)


class RunSetupFailed(AgentDenied):
    """This run's layout or copy failed verification with a clean client."""


async def _copy_skills(transport, sandbox, capture, package_root, check_order):
    from deerflow.agent_instances import skill_transfer
    from deerflow.sandbox.sandbox import Sandbox

    if not capture.files:
        return
    container_id = getattr(transport, "container_id", None)
    if container_id is not None and isinstance(sandbox, Sandbox):
        batches = skill_transfer.batches(capture)
        while (batch := await await_drained(run_file_io(next, batches, None))) is not None:
            if check_order is not None:
                await check_order()
            try:
                await await_drained(run_file_io(skill_transfer.install, container_id, batch))
            except skill_transfer.CopyRejected as exc:
                raise RunSetupFailed("The admitted public package copy is unconfirmed") from exc
        return

    # In-process clients without a native sandbox or Docker identity only have the file API.
    # A failed Docker transfer never falls back to this path.
    for relative, content in capture.files:
        destination = package_root + "/" + relative
        if check_order is not None:
            await check_order()
        await await_drained(run_file_io(sandbox.execute_command, "mkdir -p " + shlex.quote(str(PurePosixPath(destination).parent))))
        await await_drained(run_file_io(sandbox.update_file, destination, content))
        if await await_drained(run_file_io(sandbox.download_file, destination)) != content:
            raise RunSetupFailed("The admitted public package copy is unconfirmed")


async def _prepare_client(execution, baseline_provider, attached, capture, app_config, *, validate=True, on_ready=None, check_order=None):
    from deerflow.agent_instances.docker_transport import DockerControlTransport
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox
    from deerflow.spaces.docker import StorageAdapterUnsupported

    transport = DockerControlTransport(attached.container_id)
    url = "http://127.0.0.1:8080"

    def ready():
        deadline = time.monotonic() + baseline_provider.sandbox_ready_timeout()
        with httpx.Client(transport=DockerControlTransport(attached.container_id), trust_env=False) as client:
            while time.monotonic() < deadline:
                try:
                    if client.get(url + "/v1/sandbox", timeout=min(5, max(0.01, deadline - time.monotonic()))).status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(min(0.25, max(0, deadline - time.monotonic())))
        raise StorageAdapterUnsupported("Instance readiness is unconfirmed; retain its storage attachment")

    await await_drained(run_file_io(ready))
    if on_ready is not None:
        on_ready()
    paths = execution.thread_paths
    folder = paths["workspace_path"]
    sandbox = AioSandbox(
        attached.id,
        url,
        home_dir=folder,
        control_transport=transport,
        max_bash_sessions=baseline_provider._config.get("max_bash_sessions", 50),
        download_roots=("/mnt/spaces/home",),
    )
    try:
        # The run's folder, by its real path: no link in the container leads to
        # it, because a link would lead every run of the sandbox to one place.
        wanted = " ".join(shlex.quote(paths[key]) for key in ("workspace_path", "uploads_path", "outputs_path"))
        if check_order is not None:
            await check_order()
        layout = await await_drained(
            run_file_io(
                sandbox.execute_command,
                f"mkdir -p {wanted} && cd {shlex.quote(folder)} && test \"$(pwd -P)\" = {shlex.quote(folder)} && printf 'HARTMESH_HOME_READY\\n'",
            )
        )
        if "HARTMESH_HOME_READY" not in layout.splitlines():
            raise RunSetupFailed("The admitted Home layout is unconfirmed")
        # Per-run references name a content-addressed home cache. This changes
        # no process-global alias or physical attachment; ordinary home edits
        # remain data and cannot change the host definition/tool authority.
        package_root = "/mnt/spaces/home/.agent-skill-packages/" + capture.revision
        await _copy_skills(transport, sandbox, capture, package_root, check_order)
        if check_order is not None:
            await check_order()
        scoped_skills = app_config.skills.model_copy(update={"container_path": package_root})
        scoped_config = app_config.model_copy(update={"skills": scoped_skills})
        if validate:
            await execution.authority.validate(execution)
        return InstanceSandboxProvider(execution, sandbox, app_config=scoped_config, skill_revision=capture.revision, baseline=baseline_provider)
    except BaseException as exc:
        await await_drained(run_file_io(sandbox.close))
        if isinstance(exc, RunSetupFailed) and (sandbox.requires_container_recycle or sandbox.execution_outcome_uncertain):
            raise StorageAdapterUnsupported("Setup command cleanup is unconfirmed") from exc
        raise


def validate_bound_job(record, execution, bound):
    from deerflow.access import conversations
    from deerflow.runtime.run_origin import origin_kind_of

    is_job = execution is not None and origin_kind_of(record.metadata) == "subagent_batch"
    job_id = (record.kwargs or {}).get("agent_job_id")
    if not is_job and bound is None and job_id is None:
        return
    if (
        not is_job
        or bound is None
        or job_id != bound.batch_id
        or getattr(execution.connection_origin, "kind", None) != "batch_followup"
        or record.run_id != bound.run_id
        or record.thread_id != bound.thread_id
        or not conversations.requested_by(record, bound.user_id)
        or not conversations.owned_by(bound, execution.requester.subject_id)
        or execution.thread_id != bound.thread_id
        or execution.instance.id != bound.instance_id
    ):
        raise AgentDenied("The conversation job does not match its admitted run")
