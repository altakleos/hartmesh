import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace as dc_replace
from functools import partial
from typing import TYPE_CHECKING, Any, override

from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain.agents.middleware.types import ModelCallResult, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.runtime import Runtime
from langgraph.types import Command, Overwrite

from deerflow.agent_instances.runtime import check_network_decision, current_environment, network_card_allowed, network_denial_artifact
from deerflow.agents.human_input import extract_unanswered_human_input_request, read_human_input_response
from deerflow.agents.interaction_policy import resolve_run_interaction_policy
from deerflow.agents.middlewares.tool_result_meta import TOOL_META_KEY, append_notice_for_model
from deerflow.agents.thread_state import SandboxStateField, ThreadDataStateField
from deerflow.authz.sandbox_authz import (
    authorize_sandbox_execution,
    authorize_sandbox_execution_async,
    safe_app_config,
    safe_app_config_async,
)
from deerflow.config.paths import SkillSandboxScope
from deerflow.runtime.user_context import resolve_runtime_user_id
from deerflow.sandbox import get_sandbox_provider
from deerflow.sandbox.exceptions import SandboxAuthorizationError, SandboxRuntimeError
from deerflow.sandbox.identity import SKILL_SANDBOX_SCOPE_KEY
from deerflow.sandbox.lease import (
    get_sandbox_lease_manager,
    run_sync_lifecycle_operation,
    sandbox_lease_owner,
    sandbox_prewarm_cleanup_registered,
)
from deerflow.sandbox.overwrite import unwrap_sandbox
from deerflow.sandbox.prewarm import close_sandbox_prewarm, start_sandbox_prewarm
from deerflow.sandbox.sandbox_provider import get_initialized_execution_provider
from deerflow.sandbox.skill_view import DEFERRED_SKILL_VIEW_KEY, SHARED_THREAD_SKILL_VIEW_KEY, DeferredSkillView
from deerflow.sandbox.tool_lease import agent_lease_manager, ensure_agent_lease_owner, sandbox_tool_lease_scope, sandbox_tool_lease_scope_async
from deerflow.utils.file_io import await_drained

if TYPE_CHECKING:
    from deerflow.skills.storage.skill_storage import SkillStorage

logger = logging.getLogger(__name__)

NETWORK_POLICY_HUMAN_INPUT_SOURCE = "sandbox_network"
_NETWORK_POLICY_DECISIONS = frozenset({"deny", "allow_temporary", "allow_sandbox"})
_NETWORK_NOTICE_ID_PREFIX = "sandbox-network:"
_RUN_NETWORK_NOTICE = "_sandbox_network_notice"


def _result_messages(result: ToolMessage | Command) -> list:
    """The messages a tool call returned, whatever shape carried them."""
    if isinstance(result, ToolMessage):
        return [result]
    update = getattr(result, "update", None)
    messages = update.get("messages") if isinstance(update, dict) else None
    if messages is None:
        return []
    return list(messages) if isinstance(messages, (list, tuple)) else [messages]


def _own_result(messages: list, tool_call_id: str) -> ToolMessage | None:
    """The call's own result among the messages it returned.

    A provider can omit the call id, and result producers then spell it
    differently, so a lone result is the call's own whatever it carries.
    """
    results = [message for message in messages if isinstance(message, ToolMessage)]
    matching = [message for message in results if message.tool_call_id == tool_call_id]
    if matching:
        return matching[0]
    return results[0] if len(results) == 1 else None


def _asks_the_person(result: ToolMessage | Command) -> bool:
    """Whether the call's messages already hold a question that ends the turn."""
    return any(extract_unanswered_human_input_request([message]) is not None for message in _result_messages(result))


def _returned_error(result: ToolMessage | None) -> bool:
    """Whether the call's own result reports an error, from typed status only."""
    if result is None:
        return False
    meta = result.additional_kwargs.get(TOOL_META_KEY)
    return result.status == "error" or (isinstance(meta, Mapping) and meta.get("status") == "error")


def _is_network_notice(message: object) -> bool:
    if not isinstance(message, ToolMessage) or not isinstance(message.artifact, Mapping):
        return False
    human_input = message.artifact.get("human_input")
    return isinstance(human_input, Mapping) and human_input.get("source") == NETWORK_POLICY_HUMAN_INPUT_SOURCE and message.id == f"{_NETWORK_NOTICE_ID_PREFIX}{human_input.get('request_id')}"


def _has_pending_network_notice(state: dict, runtime: Runtime) -> bool:
    # Only the in-process provider path can put the ToolMessage in run context.
    notice = (runtime.context or {}).get(_RUN_NETWORK_NOTICE)
    if not isinstance(notice, ToolMessage):
        return False
    # Parallel calls may append ordinary tool results after the card.
    for message in reversed(state.get("messages", [])):
        if not isinstance(message, ToolMessage):
            break
        if message.id == notice.id and _is_network_notice(message):
            return True
    return False


def _fold_network_notices(request: ModelRequest) -> ModelRequest:
    """Give the model each refused call's result and then its notice as one tool result.

    The conversation stores two messages for the call: its own result and the
    notice that carries the approval card. A provider accepts one result per
    call, and the pairing pass inside this middleware keeps only the first, so
    the request copy joins them. Stored messages are never changed, and the
    joined copy carries both so the journal still records the card. A notice
    stored without a result, as earlier versions did, stays the call's result.
    """
    if not any(_is_network_notice(message) for message in request.messages):
        return request
    folded: list = []
    # Results of the latest AIMessage only: call ids can repeat across turns.
    results: dict[str, int] = {}
    for message in request.messages:
        if isinstance(message, AIMessage):
            results = {}
        elif isinstance(message, ToolMessage):
            position = results.get(message.tool_call_id)
            if position is not None and _is_network_notice(message):
                folded[position] = append_notice_for_model(folded[position], message)
                continue
            results[message.tool_call_id] = len(folded)
        folded.append(message)
    return request.override(messages=folded)


def _network_approval_is_non_interactive(context: Mapping[str, object]) -> bool:
    return network_card_allowed(context) is False or not resolve_run_interaction_policy({"context": context}).allows_clarification


def _run_started_its_workspace() -> bool:
    """An AI agent's run starts its workspace before the graph does.

    The conversation's saved id may be missing or name a replaced workspace. Settle
    it here, once: the agent's Home has no host copy, so a tool such as view_image
    needs the current id, and parallel tools must not each replace a stale one in
    the same step, which the sandbox reducer refuses.
    """
    environment = current_environment()
    return environment is not None and environment.provider is not None


class SandboxMiddlewareState(AgentState):
    """Compatible with the `ThreadState` schema."""

    sandbox: SandboxStateField
    thread_data: ThreadDataStateField


class SandboxMiddleware(AgentMiddleware[SandboxMiddlewareState]):
    """Create a sandbox environment and assign it to an agent.

    Lifecycle Management:
    - With lazy_init=True (default): Sandbox is acquired on first tool call
    - With lazy_init=False: Sandbox is acquired on first agent invocation (before_agent)
    - Concurrent lead/subagent executions hold independent process-local leases
    - Only the final execution release parks a remote sandbox in its warm pool
    - Provider shutdown remains the terminal cleanup boundary
    """

    state_schema = SandboxMiddlewareState

    def __init__(
        self,
        lazy_init: bool = True,
        *,
        available_skills: set[str] | None = None,
        owns_agent_skill_projection: bool = True,
        skill_storage: "SkillStorage | None" = None,
        isolate_skill_files: bool = False,
        app_config: Any | None = None,
    ):
        """Initialize sandbox middleware.

        Args:
            lazy_init: If True, defer sandbox acquisition until first tool call.
                      If False, acquire sandbox eagerly in before_agent().
                      Default is True for optimal performance.
            owns_agent_skill_projection: Whether this middleware may create or
                rebuild the thread's physical skill projection.
            skill_storage: Explicit catalog for the skill projection.
            isolate_skill_files: Use a separate provider scope for this skill
                allowlist while keeping the thread's data directories shared.
            app_config: Explicit AppConfig for skill storage resolution.
        """
        super().__init__()
        self._lazy_init = lazy_init
        self._available_skills = set(available_skills) if available_skills is not None else None
        self._owns_agent_skill_projection = owns_agent_skill_projection
        self._skill_storage = skill_storage
        if isolate_skill_files and available_skills is None:
            raise ValueError("An isolated sandbox skill view requires an explicit allowlist")
        self._isolate_skill_files = isolate_skill_files
        self._app_config = app_config

    def _bind_skill_scope(self, runtime: Runtime) -> str | None:
        context = runtime.context
        thread_id = (context or {}).get("thread_id")
        # Refuse concurrent reuse before changing the active graph's skill view.
        if thread_id:
            ensure_agent_lease_owner(context)
        if isinstance(context, dict):
            context.pop(SHARED_THREAD_SKILL_VIEW_KEY, None)
        if self._isolate_skill_files and current_environment() is not None:
            raise SandboxRuntimeError("Managed workspaces use the skill projection bound to this run")
        if not self._isolate_skill_files:
            if isinstance(context, dict):
                context.pop(SKILL_SANDBOX_SCOPE_KEY, None)
                context.pop(DEFERRED_SKILL_VIEW_KEY, None)
            return thread_id
        if not isinstance(context, dict) or not thread_id:
            raise SandboxRuntimeError("An isolated sandbox skill view requires a thread ID")
        assert self._available_skills is not None
        catalog_owner = sandbox_lease_owner(context) if self._skill_storage is not None else None
        scope = SkillSandboxScope(thread_id, self._available_skills, catalog_owner=catalog_owner)
        context[SKILL_SANDBOX_SCOPE_KEY] = scope
        return scope

    def _record_shared_thread_skill_view(
        self,
        runtime: Runtime,
        shared_view: tuple[str, ...] | None,
    ) -> None:
        if shared_view is not None and isinstance(runtime.context, dict):
            runtime.context[SHARED_THREAD_SKILL_VIEW_KEY] = shared_view

    def _prepare_projection_and_shared_view(
        self,
        thread_id: str,
        *,
        user_id: str,
    ) -> tuple[object, tuple[str, ...] | None]:
        projection = self._prepare_agent_skill_projection(thread_id, user_id=user_id)
        # Request-scoped stores may resolve the same names to different files.
        if projection is None or self._isolate_skill_files or self._skill_storage is not None or self._available_skills is None:
            return projection, None
        if not self._available_skills:
            return projection, ()
        from deerflow.skills.parser import parse_skill_file
        from deerflow.skills.projection import SkillProjectionPaths
        from deerflow.skills.storage.local_skill_storage import LocalSkillStorage

        if not isinstance(projection, SkillProjectionPaths):
            return projection, tuple(sorted(self._available_skills))
        view_storage = LocalSkillStorage(host_path=str(projection.public.parent), app_config=self._app_config)
        projected_names: set[str] = set()
        for category, category_root, skill_file in view_storage._iter_skill_files():
            parsed = parse_skill_file(skill_file, category=category, relative_path=skill_file.parent.relative_to(category_root))
            if parsed is not None:
                projected_names.add(parsed.name)
        return projection, tuple(sorted(self._available_skills & projected_names))

    def _defer_isolated_view(self, state: SandboxMiddlewareState, runtime: Runtime, scope: SkillSandboxScope) -> dict | None:
        user_id = resolve_runtime_user_id(runtime)
        owner_id = sandbox_lease_owner(runtime.context)
        if owner_id is None:
            raise SandboxRuntimeError("An isolated sandbox skill view requires an execution owner")
        runtime.context[DEFERRED_SKILL_VIEW_KEY] = DeferredSkillView(scope, user_id, owner_id, partial(self._prepare_agent_skill_projection, scope, user_id=user_id))
        # A child may start with the parent's checkpointed sandbox. Drop that
        # reference before the model or any middleware can use it.
        runtime.context.pop("sandbox_id", None)
        if state.get("sandbox") is not None:
            return {"sandbox": Overwrite(None)}
        return None

    def _prepare_agent_skill_projection(
        self,
        thread_id: str,
        *,
        user_id: str,
    ):
        """Build the run's physical skill view before any sandbox is reused."""
        if not self._owns_agent_skill_projection and not isinstance(thread_id, SkillSandboxScope):
            return None

        from deerflow.config.paths import get_paths

        # Preserve the zero-copy shared view for ordinary threads. A thread
        # that previously used a restricted Agent keeps its stable mount root;
        # an unrestricted run repopulates that root with all enabled skills.
        if self._skill_storage is None and self._available_skills is None and not get_paths().thread_skills_view_dir(thread_id, user_id=user_id).exists():
            return None

        provider = get_sandbox_provider()
        if isinstance(thread_id, SkillSandboxScope) and not self._lazy_init:
            provider.require_isolated_skill_scope()
        if not provider.supports_agent_skill_isolation:
            if self._available_skills is not None or self._skill_storage is not None:
                raise SandboxRuntimeError(f"Sandbox provider {provider.__class__.__name__} cannot enforce per-Agent skill filesystem isolation")
            # The thread projection may have been created under a different
            # provider. An unrestricted run does not need that policy view and
            # may safely use this provider's ordinary shared skill behavior.
            return None

        from deerflow.config import get_app_config
        from deerflow.skills.projection import ensure_thread_skill_projection
        from deerflow.skills.storage import get_or_new_user_skill_storage

        app_config = self._app_config if self._app_config is not None else get_app_config()
        if self._skill_storage is not None:
            from deerflow.skills.storage.skill_storage import validate_injected_skill_storage

            validate_injected_skill_storage(self._skill_storage, container_root=app_config.skills.container_path, user_id=user_id)
            return ensure_thread_skill_projection(self._skill_storage, thread_id, self._available_skills, projection_user_id=user_id)
        storage = get_or_new_user_skill_storage(user_id, app_config=app_config)
        return ensure_thread_skill_projection(storage, thread_id, self._available_skills)

    @staticmethod
    def _require_projection_support(provider, projection) -> None:
        if projection is not None and not provider.supports_agent_skill_isolation:
            raise SandboxRuntimeError(f"Sandbox provider {provider.__class__.__name__} cannot enforce per-Agent skill filesystem isolation")

    def _can_defer_sandbox_acquisition(self, state: SandboxMiddlewareState, runtime: Runtime, projection) -> bool:
        if not self._lazy_init:
            return False
        if projection is None:
            return True
        # Existing or fork-restored state must still be rebound before tools
        # can reuse a sandbox that had a different Agent skill policy.
        if state.get("sandbox") is not None or (runtime.context or {}).get("sandbox_id") is not None:
            return False
        provider = get_sandbox_provider()
        self._require_projection_support(provider, projection)
        # AIO mounts the stable projection roots during canonical acquisition.
        # Upload-based providers still need eager acquire + strict skill sync.
        return provider.supports_lazy_agent_skill_isolation

    def _acquire_sandbox(
        self,
        thread_id: str,
        *,
        user_id: str,
        owner_id: str | None,
    ) -> str:
        provider = get_sandbox_provider()
        if owner_id is None:
            if getattr(provider, "requires_instance_bound_leases", False) is True:
                raise SandboxRuntimeError("Eager sandbox acquisition requires a mutable run context")
            sandbox_id = provider.acquire(thread_id, user_id=user_id)
        else:
            sandbox_id = agent_lease_manager(provider, owner_id).acquire(
                owner_id,
                thread_id,
                user_id=user_id,
            )
        logger.info(f"Acquiring sandbox {sandbox_id}")
        return sandbox_id

    async def _acquire_sandbox_async(
        self,
        thread_id: str,
        *,
        user_id: str,
        owner_id: str | None,
    ) -> str:
        provider = get_sandbox_provider()
        if owner_id is None:
            if getattr(provider, "requires_instance_bound_leases", False) is True:
                raise SandboxRuntimeError("Eager sandbox acquisition requires a mutable run context")
            sandbox_id = await provider.acquire_async(thread_id, user_id=user_id)
        else:
            sandbox_id = await agent_lease_manager(provider, owner_id).acquire_async(
                owner_id,
                thread_id,
                user_id=user_id,
            )
        logger.info(f"Acquiring sandbox {sandbox_id}")
        return sandbox_id

    @staticmethod
    def _retain_existing_sandbox(
        state: SandboxMiddlewareState,
        *,
        thread_id: str,
        user_id: str,
        owner_id: str | None,
    ) -> str | None:
        if owner_id is None:
            return None
        sandbox, fork_restored = unwrap_sandbox(state.get("sandbox"))
        if not isinstance(sandbox, dict) or fork_restored:
            return None
        sandbox_id = sandbox.get("sandbox_id")
        if isinstance(sandbox_id, str):
            provider = get_sandbox_provider()
            sandbox_id = agent_lease_manager(provider, owner_id).reuse_or_acquire(
                owner_id,
                sandbox_id,
                thread_id=thread_id,
                user_id=user_id,
            )
            return sandbox_id
        return None

    @staticmethod
    async def _retain_existing_sandbox_async(
        state: SandboxMiddlewareState,
        *,
        thread_id: str,
        user_id: str,
        owner_id: str | None,
    ) -> str | None:
        if owner_id is None:
            return None
        sandbox, fork_restored = unwrap_sandbox(state.get("sandbox"))
        if not isinstance(sandbox, dict) or fork_restored:
            return None
        sandbox_id = sandbox.get("sandbox_id")
        if isinstance(sandbox_id, str):
            provider = get_sandbox_provider()
            sandbox_id = await agent_lease_manager(provider, owner_id).reuse_or_acquire_async(
                owner_id,
                sandbox_id,
                thread_id=thread_id,
                user_id=user_id,
            )
            return sandbox_id
        return None

    async def _release_sandbox_async(
        self,
        sandbox_id: str,
        *,
        owner_id: str | None,
    ) -> None:
        provider = get_sandbox_provider()
        if owner_id is not None:
            await get_sandbox_lease_manager(provider).release_async(owner_id)
            return
        if getattr(provider, "requires_instance_bound_leases", False) is not True:
            await await_drained(asyncio.to_thread(provider.release, sandbox_id))

    @override
    def before_agent(self, state: SandboxMiddlewareState, runtime: Runtime) -> dict | None:
        from deerflow.agent_instances.first_tool import deferred_provider

        thread_id = self._bind_skill_scope(runtime)
        if thread_id is None or deferred_provider() is not None:
            return super().before_agent(state, runtime)
        if isinstance(thread_id, SkillSandboxScope) and self._lazy_init:
            return self._defer_isolated_view(state, runtime, thread_id)
        if not self._isolate_skill_files:
            self._apply_network_policy_response(state, runtime)
        user_id = resolve_runtime_user_id(runtime)
        projection, shared_view = self._prepare_projection_and_shared_view(thread_id, user_id=user_id)
        self._record_shared_thread_skill_view(runtime, shared_view)
        owner_id = sandbox_lease_owner(runtime.context)

        if self._can_defer_sandbox_acquisition(state, runtime, projection) and not _run_started_its_workspace():
            # Bind the execution lease only when a sandbox-backed tool actually
            # touches the persisted sandbox. Runs that only answer or return a
            # terminal Command must not leave an unused owner behind when the
            # graph bypasses after_agent.
            return super().before_agent(state, runtime)

        existing_sandbox_id = self._read_sandbox_id_from_state(state)
        if existing_sandbox_id is None or projection is not None:
            # Phase 3: enforce sandbox:execute authorization before acquiring
            # (eager path). On deny, skip the eager acquisition instead of
            # raising: an exception here is outside any tool call, so it would
            # surface as a run-level graph error rather than the RFC §9
            # friendly ToolMessage. Shared-view runs skip and defer to the lazy
            # gate inside ``ensure_sandbox_initialized``. Policy-scoped runs
            # abort here because retaining an older checkpointed sandbox would
            # bypass the new filesystem view.
            try:
                authorize_sandbox_execution(
                    context=runtime.context or {},
                    app_config=safe_app_config(),
                )
            except SandboxAuthorizationError:
                if projection is not None:
                    # An explicit skill policy cannot leave a checkpointed,
                    # previously shared sandbox reusable by downstream tools.
                    # Abort this run before the model can reach that state.
                    raise
                logger.info("Sandbox execution denied for this role; skipping eager sandbox acquisition (thread_id=%s)", thread_id)
                return None
            provider = get_sandbox_provider()
            self._require_projection_support(provider, projection)
            sandbox_id = self._acquire_sandbox(
                thread_id,
                user_id=user_id,
                owner_id=owner_id,
            )
            if runtime.context is not None:
                runtime.context["sandbox_id"] = sandbox_id
            try:
                if projection is not None:
                    provider.sync_agent_skills(
                        sandbox_id,
                        thread_id=thread_id,
                        user_id=user_id,
                        projection=projection,
                    )
            except BaseException:
                if owner_id is not None:
                    get_sandbox_lease_manager(provider).release(owner_id)
                else:
                    provider.release(sandbox_id)
                if runtime.context is not None:
                    runtime.context.pop("sandbox_id", None)
                raise
            logger.info(f"Assigned sandbox {sandbox_id} to thread {thread_id}")
            if existing_sandbox_id == sandbox_id:
                return super().before_agent(state, runtime)
            if existing_sandbox_id is not None:
                return {
                    "sandbox": Overwrite({"sandbox_id": sandbox_id}),
                }
            return {"sandbox": {"sandbox_id": sandbox_id}}
        retained_id = self._retain_existing_sandbox(
            state,
            thread_id=thread_id,
            user_id=user_id,
            owner_id=owner_id,
        )
        if retained_id is not None:
            if runtime.context is not None:
                runtime.context["sandbox_id"] = retained_id
            if retained_id != existing_sandbox_id:
                return {"sandbox": Overwrite({"sandbox_id": retained_id})}
        return super().before_agent(state, runtime)

    def _apply_network_policy_response(self, state: SandboxMiddlewareState, runtime: Runtime) -> None:
        from deerflow.agent_instances.runtime import current_environment

        environment = current_environment()
        sandbox_id = self._read_sandbox_id_from_state(state)
        if sandbox_id is None and environment is None:
            return
        messages = state.get("messages", [])
        response = None
        for message in reversed(messages):
            if not isinstance(message, HumanMessage):
                continue
            candidate = read_human_input_response(message.additional_kwargs)
            # A network decision is actionable only when it is the current
            # user turn. Stop at the newest HumanMessage so an older persisted
            # card response cannot be re-applied after ordinary conversation.
            if candidate is None or candidate["source"] != NETWORK_POLICY_HUMAN_INPUT_SOURCE:
                return
            response = candidate
            break
        if response is None or response["response_kind"] != "option":
            return
        if sandbox_id is None:
            raise SandboxRuntimeError("The original sandbox is unavailable")
        decision = response["option_id"]
        if decision not in _NETWORK_POLICY_DECISIONS:
            raise SandboxRuntimeError("Invalid sandbox network approval response")
        context = runtime.context or {}
        applied = context.setdefault("sandbox_network_decisions_applied", set())
        marker = (sandbox_id, response["request_id"], decision)
        if marker in applied and environment is None:
            return
        if environment is not None:
            from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY

            check_network_decision({AGENT_EXECUTION_CONTEXT_KEY: environment.execution}, decision)
        else:
            check_network_decision(context, decision)
        provider = get_sandbox_provider()
        if environment is not None:
            answer = environment.network_answer
            if provider is not environment.provider or provider is None or provider.sandbox_network_mode() != "allowlist":
                raise SandboxRuntimeError("The original sandbox is unavailable")
            if answer is not None and (not answer.verified or answer.reply != response or answer.sandbox_id != sandbox_id):
                raise SandboxRuntimeError("The network answer does not match this run")
            submit = answer is not None and not answer.replay and not answer.applied
            if submit:
                environment.execution.validate_sync(environment)
                answer.submitted = True
            result = provider.resident_network_decision(sandbox_id, response["request_id"], decision, action="apply" if submit else "inspect")
            if result != ("applied" if submit else "confirmed"):
                raise SandboxRuntimeError("The network decision could not be confirmed")
            if answer is not None:
                answer.applied = True
            applied.add(marker)
            return
        if provider.sandbox_network_mode() != "allowlist":
            return
        if not provider.decide_network_policy_request(sandbox_id, response["request_id"], decision):
            raise SandboxRuntimeError("The sandbox network decision could not be confirmed. It is stale or does not belong to this sandbox, it may already have taken effect, or the sandbox proxy is unavailable")
        applied.add(marker)

    @override
    async def abefore_agent(self, state: SandboxMiddlewareState, runtime: Runtime) -> dict | None:
        from deerflow.agent_instances.first_tool import deferred_provider

        thread_id = self._bind_skill_scope(runtime)
        if thread_id is None or deferred_provider() is not None:
            return await super().abefore_agent(state, runtime)
        if isinstance(thread_id, SkillSandboxScope) and self._lazy_init:
            return self._defer_isolated_view(state, runtime, thread_id)
        if not self._isolate_skill_files:
            await run_sync_lifecycle_operation(self._apply_network_policy_response, state, runtime)
        user_id = resolve_runtime_user_id(runtime)
        projection, shared_view = await run_sync_lifecycle_operation(self._prepare_projection_and_shared_view, thread_id, user_id=user_id)
        self._record_shared_thread_skill_view(runtime, shared_view)
        owner_id = sandbox_lease_owner(runtime.context)

        if self._can_defer_sandbox_acquisition(state, runtime, projection) and not _run_started_its_workspace():
            return await super().abefore_agent(state, runtime)

        existing_sandbox_id = self._read_sandbox_id_from_state(state)
        if existing_sandbox_id is None or projection is not None:
            # Phase 3: enforce sandbox:execute authorization before acquiring
            # (eager path, async counterpart of the gate in before_agent). On
            # deny, shared-view runs skip and defer to the lazy tool gate;
            # policy-scoped runs abort before an older sandbox can be reused.
            try:
                await authorize_sandbox_execution_async(
                    context=runtime.context or {},
                    app_config=await safe_app_config_async(),
                )
            except SandboxAuthorizationError:
                if projection is not None:
                    raise
                logger.info("Sandbox execution denied for this role; skipping eager sandbox acquisition (thread_id=%s)", thread_id)
                return None
            provider = get_sandbox_provider()
            self._require_projection_support(provider, projection)
            sandbox_id = await self._acquire_sandbox_async(
                thread_id,
                user_id=user_id,
                owner_id=owner_id,
            )
            if runtime.context is not None:
                runtime.context["sandbox_id"] = sandbox_id
            try:
                if projection is not None:
                    await provider.sync_agent_skills_async(
                        sandbox_id,
                        thread_id=thread_id,
                        user_id=user_id,
                        projection=projection,
                    )
            except BaseException:
                await self._release_sandbox_async(
                    sandbox_id,
                    owner_id=owner_id,
                )
                if runtime.context is not None:
                    runtime.context.pop("sandbox_id", None)
                raise
            logger.info(f"Assigned sandbox {sandbox_id} to thread {thread_id}")
            if existing_sandbox_id == sandbox_id:
                return await super().abefore_agent(state, runtime)
            if existing_sandbox_id is not None:
                return {
                    "sandbox": Overwrite({"sandbox_id": sandbox_id}),
                }
            return {"sandbox": {"sandbox_id": sandbox_id}}
        retained_id = await self._retain_existing_sandbox_async(
            state,
            thread_id=thread_id,
            user_id=user_id,
            owner_id=owner_id,
        )
        if retained_id is not None:
            if runtime.context is not None:
                runtime.context["sandbox_id"] = retained_id
            if retained_id != existing_sandbox_id:
                return {"sandbox": Overwrite({"sandbox_id": retained_id})}
        return await super().abefore_agent(state, runtime)

    @override
    @hook_config(can_jump_to=["end"])
    def before_model(self, state: SandboxMiddlewareState, runtime: Runtime) -> dict | None:
        if _has_pending_network_notice(state, runtime):
            return {"jump_to": "end"}
        # LangChain registers both halves of this hook as one graph node. An
        # async-only override would make compiled invoke()/stream() fail even
        # with prewarm disabled. Sync runs retain ordinary lazy acquisition.
        return super().before_model(state, runtime)

    @override
    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state: SandboxMiddlewareState, runtime: Runtime) -> dict | None:
        if _has_pending_network_notice(state, runtime):
            return {"jump_to": "end"}
        # This deliberately starts but does not await acquisition. The model's
        # first response then overlaps Docker startup; the first sandbox tool
        # claims the same task through ensure_sandbox_initialized_async().
        if self._lazy_init and not self._isolate_skill_files and state.get("sandbox") is None and current_environment() is None:
            start_sandbox_prewarm(state, runtime)
        return await super().abefore_model(state, runtime)

    @override
    def after_agent(self, state: SandboxMiddlewareState, runtime: Runtime) -> dict | None:
        sandbox, fork_restored = unwrap_sandbox(state.get("sandbox"))
        if sandbox is not None:
            sandbox_id = sandbox["sandbox_id"]
            if fork_restored:
                # The wrapped value replays the parent thread's sandbox state;
                # releasing it here would evict the parent's warm sandbox.
                logger.info(f"Not releasing fork-restored sandbox {sandbox_id}")
                return None
            logger.info(f"Releasing sandbox {sandbox_id}")
            provider = get_sandbox_provider()
            owner_id = sandbox_lease_owner(runtime.context)
            if owner_id is not None:
                get_sandbox_lease_manager(provider).release(owner_id)
            elif getattr(provider, "requires_instance_bound_leases", False) is not True:
                provider.release(sandbox_id)
            return None

        if (runtime.context or {}).get("sandbox_id") is not None:
            sandbox_id = runtime.context.get("sandbox_id")
            logger.info(f"Releasing sandbox {sandbox_id} from context")
            provider = get_sandbox_provider()
            owner_id = sandbox_lease_owner(runtime.context)
            if owner_id is not None:
                get_sandbox_lease_manager(provider).release(owner_id)
            elif getattr(provider, "requires_instance_bound_leases", False) is not True:
                provider.release(sandbox_id)
            return None

        # No sandbox to release
        return super().after_agent(state, runtime)

    @override
    async def aafter_agent(self, state: SandboxMiddlewareState, runtime: Runtime) -> dict | None:
        await close_sandbox_prewarm(runtime)
        if sandbox_prewarm_cleanup_registered(runtime.context):
            # The existing outer execution fence retains this holder through
            # cancellation and finalization, then performs the ordinary release.
            return await super().aafter_agent(state, runtime)
        sandbox, fork_restored = unwrap_sandbox(state.get("sandbox"))
        if sandbox is not None:
            sandbox_id = sandbox["sandbox_id"]
            if fork_restored:
                # The wrapped value replays the parent thread's sandbox state;
                # releasing it here would evict the parent's warm sandbox.
                logger.info(f"Not releasing fork-restored sandbox {sandbox_id}")
                return None
            logger.info(f"Releasing sandbox {sandbox_id}")
            await self._release_sandbox_async(
                sandbox_id,
                owner_id=sandbox_lease_owner(runtime.context),
            )
            return None

        if (runtime.context or {}).get("sandbox_id") is not None:
            sandbox_id = runtime.context.get("sandbox_id")
            logger.info(f"Releasing sandbox {sandbox_id} from context")
            await self._release_sandbox_async(
                sandbox_id,
                owner_id=sandbox_lease_owner(runtime.context),
            )
            return None

        # No sandbox to release
        return await super().aafter_agent(state, runtime)

    # ------------------------------------------------------------------
    # Tool-call wrappers: persist lazily-acquired sandbox state into the
    # graph state via Command(update=...).
    #
    # Background:
    #   ``ensure_sandbox_initialized*`` in ``deerflow.sandbox.tools`` mutates
    #   ``runtime.state["sandbox"]`` directly. That mutation is local to the
    #   current tool invocation and is NOT picked up by LangGraph's channel
    #   reducer, so subsequent graph steps (and downstream consumers such as
    #   ``ToolOutputBudgetMiddleware`` and the sub-agent ``task_tool``)
    #   cannot observe the sandbox id. Wrapping the tool call lets us detect
    #   a fresh lazy init by diffing the state snapshot before/after the
    #   handler and emit a proper state update via ``Command``.
    # ------------------------------------------------------------------

    @staticmethod
    def _read_sandbox_id_from_state(state: object) -> str | None:
        if not isinstance(state, dict):
            return None
        sandbox_state, _ = unwrap_sandbox(state.get("sandbox"))
        if not isinstance(sandbox_state, dict):
            return None
        sandbox_id = sandbox_state.get("sandbox_id")
        return sandbox_id if isinstance(sandbox_id, str) and sandbox_id else None

    @staticmethod
    def attach_sandbox_update(
        result: ToolMessage | Command,
        sandbox_id: str,
        *,
        overwrite: bool = False,
    ) -> ToolMessage | Command:
        """Wrap or merge ``result`` so that ``sandbox.sandbox_id`` is persisted.

        - ``ToolMessage`` -> ``Command(update={"sandbox": ..., "messages": [msg]})``
        - ``Command`` with dict update -> merge ``sandbox`` key, preserve all
          existing fields (``messages``, ``goto``, ``graph``, ``resume``, ...).
        - ``Command`` with non-dict / None update -> leave it untouched to
          avoid silent data loss on unknown update shapes.
        """
        from deerflow.agent_instances.first_tool import deferred_provider

        if isinstance(result, Command) and not isinstance(result.update, dict):
            return result
        provider = deferred_provider()
        if provider is not None:
            # Parallel tools can all replace the same saved id. LangGraph
            # accepts just one Overwrite for the channel in a graph step.
            if provider.get(sandbox_id) is None or not provider.state_published.acquire(blocking=False):
                return result
            overwrite = True
        sandbox_value: object = {"sandbox_id": sandbox_id}
        if overwrite:
            sandbox_value = Overwrite(sandbox_value)
        sandbox_update = {"sandbox": sandbox_value}

        if isinstance(result, ToolMessage):
            return Command(update={**sandbox_update, "messages": [result]})

        existing_update = result.update
        if isinstance(existing_update, dict):
            merged_update = {**existing_update, **sandbox_update}
            return dc_replace(result, update=merged_update)
        return result

    @staticmethod
    def _read_sandbox_id_from_request(request: ToolCallRequest) -> str | None:
        """Read sandbox_id from runtime.state (where ensure_sandbox_initialized writes)."""
        runtime = request.runtime
        if runtime is None or runtime.state is None:
            return None
        return SandboxMiddleware._read_sandbox_id_from_state(runtime.state)

    def _after_tool(self, request, result, previous):
        from deerflow.agent_instances.first_tool import deferred_provider

        if (provider := deferred_provider()) is not None:
            # A helper may have acquired the shared client without writing
            # this graph's state. A saved id alone never authorizes a drain.
            if provider.sandbox is None or provider.binding.closed:
                return result, None
            current = provider.sandbox.id
        else:
            current = self._read_sandbox_id_from_request(request)
            if current is None or current == previous:
                return result, previous
        return self.attach_sandbox_update(result, current, overwrite=previous is not None), current

    @override
    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command],
    ) -> ToolMessage | Command:
        with sandbox_tool_lease_scope(request.runtime):
            prev_sandbox_id = self._read_sandbox_id_from_request(request)
            result = handler(request)
            result, sandbox_id = self._after_tool(request, result, prev_sandbox_id)
            return self._maybe_request_network_approval(request, result, sandbox_id)

    @override
    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]],
    ) -> ToolMessage | Command:
        async with sandbox_tool_lease_scope_async(request.runtime):
            prev_sandbox_id = self._read_sandbox_id_from_request(request)
            result = await handler(request)
            result, sandbox_id = self._after_tool(request, result, prev_sandbox_id)
            if sandbox_id is None:
                return result
            context = getattr(request.runtime, "context", None) or {}
            provider = get_initialized_execution_provider()
            if provider is None:
                return result
            if provider.sandbox_network_mode() != "allowlist":
                return result
            if _network_approval_is_non_interactive(context) or context.get("is_subagent"):
                if network_card_allowed(context) is not None:
                    return await run_sync_lifecycle_operation(network_denial_artifact, provider, sandbox_id, result)
                if not await provider.deny_pending_network_policy_events_async(sandbox_id):
                    logger.warning("Failed to drain sandbox network policy events for non-interactive sandbox %s", sandbox_id)
                return result
            if _asks_the_person(result):
                # One card at a time: the refusal stays queued in the proxy.
                return result
            events = await provider.consume_network_policy_events_async(sandbox_id)
            return self._network_approval_result(request, result, sandbox_id, events)

    def _maybe_request_network_approval(
        self,
        request: ToolCallRequest,
        result: ToolMessage | Command,
        sandbox_id: str | None,
    ) -> ToolMessage | Command:
        if sandbox_id is None:
            return result
        context = getattr(request.runtime, "context", None) or {}
        provider = get_initialized_execution_provider()
        if provider is None:
            return result
        if provider.sandbox_network_mode() != "allowlist":
            return result
        if _network_approval_is_non_interactive(context) or context.get("is_subagent"):
            if network_card_allowed(context) is not None:
                return network_denial_artifact(provider, sandbox_id, result)
            if not provider.deny_pending_network_policy_events(sandbox_id):
                logger.warning("Failed to drain sandbox network policy events for non-interactive sandbox %s", sandbox_id)
            return result
        if _asks_the_person(result):
            # One card at a time: the refusal stays queued in the proxy.
            return result
        events = provider.consume_network_policy_events(sandbox_id)
        return self._network_approval_result(request, result, sandbox_id, events)

    def _network_approval_result(
        self,
        request: ToolCallRequest,
        result: ToolMessage | Command,
        sandbox_id: str,
        events: list[dict[str, object]],
    ) -> ToolMessage | Command:
        if not events:
            return result
        event = events[0]
        request_id = event.get("request_id")
        host = event.get("host")
        port = event.get("port")
        if not isinstance(request_id, str) or not isinstance(host, str) or not isinstance(port, int):
            logger.warning("Ignoring malformed trusted sandbox network event: %r", event)
            return result
        tool_call_id = str(request.tool_call.get("id") or "")
        tool_name = str(request.tool_call.get("name") or "sandbox")
        ttl_seconds = get_sandbox_provider().sandbox_network_temporary_grant_ttl()
        ttl_label = f"{ttl_seconds // 60} minutes" if ttl_seconds % 60 == 0 else f"{ttl_seconds} seconds"
        result_messages = _result_messages(result)
        own_result = _own_result(result_messages, tool_call_id)
        if own_result is not None:
            tool_call_id = own_result.tool_call_id
        outcome = "returned an error" if _returned_error(own_result) else "ran and returned its result"
        message = ToolMessage(
            id=f"{_NETWORK_NOTICE_ID_PREFIX}{request_id}",
            content=(
                f"The {tool_name} call {outcome}. A connection to {host}:{port} was refused by the sandbox network policy. Choose whether this destination should be available. Ask the agent to run it again only if it needs that connection."
            ),
            tool_call_id=tool_call_id,
            name=tool_name,
            artifact={
                "human_input": {
                    "version": 1,
                    "kind": "human_input_request",
                    "source": NETWORK_POLICY_HUMAN_INPUT_SOURCE,
                    "request_id": request_id,
                    "tool_call_id": tool_call_id,
                    "clarification_type": "risk_confirmation",
                    "title": "Sandbox network access",
                    "question": f"Allow this sandbox to connect to {host}:{port}?",
                    "context": "Private, loopback, link-local, multicast, and cloud metadata addresses can never be approved.",
                    "input_mode": "single_choice",
                    "details": {"host": host, "port": port, "ttl_seconds": ttl_seconds},
                    "options": [
                        {"id": "deny", "label": "Deny", "value": "Deny network access"},
                        {"id": "allow_temporary", "label": f"Allow for {ttl_label}", "value": f"Allow network access for {ttl_label}"},
                        *([{"id": "allow_sandbox", "label": "Allow for this sandbox", "value": "Allow network access for this sandbox"}] if network_card_allowed(getattr(request.runtime, "context", None)) is None else []),
                    ],
                }
            },
        )
        # Command.goto adds a destination. The compiled tools-to-model edge
        # also runs, so stop that edge in before_model using this run's notice.
        if request.runtime.context is not None:
            request.runtime.context[_RUN_NETWORK_NOTICE] = message
        # The call's own result stays first; the notice with its card is last.
        update: dict = {"messages": [*result_messages, message], "sandbox": {"sandbox_id": sandbox_id}}
        if isinstance(result, Command) and isinstance(result.update, dict):
            update = {**result.update, "messages": [*result_messages, message]}
            update.setdefault("sandbox", {"sandbox_id": sandbox_id})
        if current_environment() is not None and not (isinstance(result, Command) and isinstance(result.update, dict) and "sandbox" in result.update):
            # A parallel call owns the state update, or the id was already saved.
            update.pop("sandbox", None)
        return Command(update=update, goto=END)

    @override
    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> ModelCallResult:
        return handler(_fold_network_notices(request))

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelCallResult:
        return await handler(_fold_network_notices(request))
