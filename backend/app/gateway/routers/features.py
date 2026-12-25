"""Read-only feature-flag endpoint for the frontend bootstrap.

Reports which optional features are exposed over HTTP so the frontend can gate
UI and avoid firing requests that the backend would reject. Config-only flags
read through ``get_config`` so edits to ``config.yaml`` take effect on the next
request, while startup-scoped capabilities report the runtime that actually
started.
"""

import asyncio
import logging
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from pydantic_core import PydanticOmit
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.gateway import chat_model_choice, first_page
from app.gateway.auth import people_page
from app.gateway.auth.mode import local_registration_open
from app.gateway.browser_capability import browser_capability
from app.gateway.conversation_access import conversation_references_enabled
from app.gateway.customer_administration import request_customer_administration_policy, resolve_customer_management_actor
from app.gateway.deps import get_config, get_current_user_from_request
from app.gateway.internal_auth import get_trusted_internal_owner_user_id
from app.gateway.routers import password_links
from app.gateway.routers.thread_activity import thread_activity_available
from app.gateway.routers.voice_input import composer_voice_allowed
from app.gateway.run_models import MAX_CONVERSATION_REFERENCES
from app.gateway.search_corpus import available_message_search_provider
from app.telegram_bots.router import telegram_feature
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.service import NOT_DELETED
from deerflow.config import synth_start, where_text_goes
from deerflow.config.app_config import AppConfig
from deerflow.config.scheduler_config import DEFAULT_MAX_ACTIVE_TASKS_PER_USER
from deerflow.config.tenant_bundle import MAX_COMPANY_NAME_CHARS, MAX_SUPPORT_URL_CHARS, TenantBundle, configured_tenant_bundle
from deerflow.config.ui_config import MAX_ABOUT_MARKDOWN_CHARS, MAX_STARTER_PROMPT_CHARS, MAX_STARTER_TITLE_CHARS, MAX_STARTERS, UiConfig
from deerflow.features.resources import StorageFeatureLinkRow
from deerflow.files.store import supports_descriptor_reads
from deerflow.knowledge.providers import get_knowledge_capabilities
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.runtime.customer_administration import CustomerManagementActor
from deerflow.scheduler.runtime import scheduler_tools_enabled
from deerflow.subagents.capacity import configured_subagent_max_running
from deerflow.utils.file_io import run_file_io

router = APIRouter(prefix="/api", tags=["features"])
logger = logging.getLogger(__name__)


class AgentsApiFeature(BaseModel):
    """Availability of the custom-agent management API."""

    enabled: bool = Field(..., description="Whether the agents_api routes are exposed over HTTP")


class StorageSpacesFeature(BaseModel):
    enabled: bool = False
    backend: str | None = None
    native_attachments: bool = False
    editor_concurrency: str | None = None
    user_spaces: bool = False
    state: Literal["off", "ready", "incomplete", "unavailable"] = "off"
    reason: str | None = None
    own: Literal["ready", "not-assigned", "no-seat", "unverified", "fault"] = "ready"


class SeatCount(BaseModel):
    allowed: int = 0
    in_use: int = 0


class AccountsFeature(BaseModel):
    seats: SeatCount = Field(default_factory=SeatCount)


class SynthAllowance(SeatCount):
    """How many synths the company may have and one person may own; `allowed` is the value of `HARTMESH_SYNTHS`."""

    per_user: int = 0
    mine: int = 0


class AgentInstancesFeature(BaseModel):
    connections: bool = False
    enabled: bool = False
    # The caller may read the company's synths and give one an owner.
    administrator: bool = False
    execution: Literal["ready", "unavailable"] = "unavailable"
    reason: str | None = None
    synths: SynthAllowance = Field(default_factory=SynthAllowance)


class FileBrowserOperations(BaseModel):
    personal: list[str] = Field(default_factory=list)
    shared: list[str] = Field(default_factory=list)
    agent: list[str] = Field(default_factory=list)


class FileBrowserFeature(BaseModel):
    versions: list[int] = Field(default_factory=lambda: [1])
    storage_mode: Literal["ordinary", "spaces", "unavailable"]
    operations: FileBrowserOperations = Field(default_factory=FileBrowserOperations)

    @classmethod
    def for_storage(cls, storage: StorageSpacesFeature, instances: AgentInstancesFeature):
        supports_selection = supports_descriptor_reads()
        personal = ["select", "folder", "remove"] if supports_selection else ["select", "folder"]
        if storage.state == "off":
            operations = FileBrowserOperations(personal=personal, shared=["select", "folder", "remove"]) if supports_selection else FileBrowserOperations()
            return cls(storage_mode="ordinary", operations=operations)
        if storage.state == "unavailable":
            return cls(storage_mode="unavailable")
        return cls(storage_mode="spaces", operations=FileBrowserOperations(personal=personal, shared=["select", "folder", "remove"], agent=["select", "folder", "content", "text"] if instances.enabled else []))


class SharedConversationsFeature(BaseModel):
    version: Literal[1] = 1
    operations: list[Literal["read", "publish", "continue"]] = Field(default_factory=lambda: ["read", "publish", "continue"])


class BrowserControlFeature(BaseModel):
    """Availability of live agentic browser control."""

    enabled: bool = Field(..., description="Whether the live browser routes and UI are available")


class McpTasksFeature(BaseModel):
    """Availability of the durable MCP task runtime."""

    enabled: bool = Field(..., description="Whether durable MCP task APIs and UI are available")


class SubagentBatchesFeature(BaseModel):
    """Persistence, worker, and process capacity for native-subagent batches."""

    enabled: bool = Field(..., description="Compatibility alias for worker_running")
    repository_available: bool = Field(..., description="Whether durable batch history APIs are available")
    worker_running: bool = Field(..., description="Whether this Gateway process is executing durable batch work")
    max_running: int = Field(..., description="Native subagent execution slots in this Gateway process")


class ConversationReferencesFeature(BaseModel):
    """Availability of explicit conversation references on run requests."""

    enabled: bool = Field(..., description="Whether the opt-in read_conversation tool is configured, so run requests may carry conversation_references")
    max_references: int = Field(..., description="Maximum conversation references accepted on one run request")


class KnowledgeBaseFeature(BaseModel):
    """Availability of capability-driven retrieval scope selection in chat."""

    scope_selection_enabled: bool = Field(
        ...,
        description="Whether chat may select a per-message knowledge retrieval scope",
    )


class UiStarter(BaseModel):
    """One thing Home offers before anyone has typed."""

    id: str = Field(..., max_length=64, description="Stable identifier; the grid's key")
    title: str = Field(..., max_length=MAX_STARTER_TITLE_CHARS, description="The words on the tile")
    prompt: str = Field(..., max_length=MAX_STARTER_PROMPT_CHARS, description="What choosing the tile puts in the message box; nothing is sent")


class UiFeature(BaseModel):
    """What the deployment says the workspace should show."""

    technical_screens: bool = Field(..., description="Whether this person is shown the technical screens: they are switched on and the person is an administrator")
    profile: Literal["business", "developer"] = Field(..., description="The same answer for a web client that does not know `technical_screens`: 'developer' where it is true, else 'business'")
    starters: list[UiStarter] = Field(..., max_length=MAX_STARTERS, description="Home's starter grid, in the order it is shown")
    about_markdown: str | None = Field(
        default=None,
        max_length=MAX_ABOUT_MARKDOWN_CHARS,
        exclude_if=lambda value: value is None,
        description="Operator-authored replacement for About. Absent uses the built-in panel. An empty string replaces it with no content.",
    )


class BrandColors(BaseModel):
    """The two colours the tenant bundle names, as #rrggbb, or nothing."""

    primary: str | None = Field(..., description="Primary brand colour as #rrggbb, or null")
    secondary: str | None = Field(..., description="Secondary brand colour as #rrggbb, or null")


class ProviderSupport(BaseModel):
    """Operator support, separate from the customer's workspace identity."""

    display_name: str | None = Field(default=None, max_length=MAX_COMPANY_NAME_CHARS)
    support_url: str | None = Field(default=None, max_length=MAX_SUPPORT_URL_CHARS)


class BrandingFeature(BaseModel):
    """Whose workspace this is, as the tenant bundle says; every field is optional."""

    company_name: str | None = Field(..., max_length=MAX_COMPANY_NAME_CHARS, description="The company the workspace shows, or null for the product's own name")
    colors: BrandColors
    has_logo: bool = Field(..., description="Whether GET /api/branding/logo serves a picture")
    provider: ProviderSupport = Field(default_factory=ProviderSupport)


class CustomerAdministrationFeature(BaseModel):
    """Effective operations available to this caller in the active host."""

    plugin_management: bool = False
    local_skill_management: bool = False
    local_mcp_management: bool = False
    provider_operations: bool = False


class TelegramFeature(BaseModel):
    enabled: bool = False
    bots: Literal["ready", "unavailable"] = "unavailable"
    reason: str | None = None
    voice: Literal["available", "unavailable"] = "unavailable"
    voice_provider: Literal["openai", "gemini"] | None = None


async def _customer_administration_feature(request: Request, config: AppConfig, *, actor: CustomerManagementActor | None = None) -> CustomerAdministrationFeature:
    policy = request_customer_administration_policy(request)
    if actor is None:
        actor = await resolve_customer_management_actor(request)
    administrator = actor.administrator is True
    if not administrator and getattr(actor, "private_skill_owner", False) is not True:
        return CustomerAdministrationFeature()
    private_supported = False
    if policy.local_skill_management:
        from app.gateway.routers.skills import _get_owned_private_skill_storage

        try:
            storage = await asyncio.to_thread(_get_owned_private_skill_storage, config)
            await asyncio.to_thread(storage._require_private_writable_path, storage.get_user_custom_root())
            private_supported = True
        except Exception:
            pass
    plugin_supported = False
    if policy.plugin_management and administrator:
        from app.gateway.app import _resolve_extension_plugin_management_async

        loaded = getattr(request.app.state, "extensions", None)
        for source, plugin in getattr(loaded, "plugins", ()):
            from deerflow.extensions.plugin_tools import plugin_settings

            if plugin_settings(source, plugin)["enabled"] is not True:
                continue
            if any(item.purpose == "management" for item in (*plugin.backend, *plugin.tools)):
                if await _resolve_extension_plugin_management_async(request, plugin.namespace, "write") is True:
                    plugin_supported = True
                    break
    return CustomerAdministrationFeature(
        plugin_management=plugin_supported,
        local_skill_management=private_supported,
        local_mcp_management=administrator and policy.local_mcp_management and bool(policy.approved_local_launches),
    )


class ScheduledTasksFeature(BaseModel):
    """Availability of scheduled tasks in this Gateway process."""

    available: bool = Field(..., description="Whether the scheduled-task APIs have persistence (tasks can be listed and managed)")
    running: bool = Field(..., description="Whether this process's scheduler poller is running, so tasks run on schedule and new tasks can be created")
    tool_enabled: bool = Field(..., description="Whether chats can create and manage tasks and scheduled runs can stop their own schedule")
    min_interval_seconds: int = Field(..., description="Shortest interval and earliest one-time delay, in seconds")
    max_active_tasks_per_user: int = Field(..., description="Per-person limit on enabled and running scheduled tasks")
    group_notifications: bool = Field(..., description="Whether scheduled tasks support explicitly selected group notifications")


class ThreadActivityFeature(BaseModel):
    """Availability of the activity feed and per-user read markers."""

    available: bool = Field(..., description="Whether GET /api/thread-activity, POST /api/threads/{thread_id}/read and the thread search `unread` field work (SQL persistence)")


class ConnectionSignInFeature(BaseModel):
    enabled: bool = False
    reason: Literal["no-secret", "no-database", "no-public-host"] | None = "no-database"
    attention: int = 0
    attention_services: list[str] = []
    verification: bool = False


async def _connection_sign_in(request: Request) -> ConnectionSignInFeature:
    from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
    from app.gateway.deps import is_admin_user

    service = getattr(request.app.state, "connection_service", None)
    if service is None:
        return ConnectionSignInFeature()
    if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION:
        return ConnectionSignInFeature(reason=service.reason, enabled=service.reason is None, verification=service.verification)
    user = await get_current_user_from_request(request)
    projection = await run_file_io(service.feature, str(user.id), await is_admin_user(request))
    return ConnectionSignInFeature.model_validate(projection)


class VoiceInputFeature(BaseModel):
    enabled: bool = False
    max_audio_bytes: int = 0
    max_duration_seconds: int = 0


class DescribedOnceOpen:
    """Leaves a field out of the API description while what it tells of is closed."""

    def __init__(self, is_open: Callable[[], bool]):
        self.is_open = is_open

    def __get_pydantic_json_schema__(self, schema, handler):
        if not self.is_open():
            raise PydanticOmit
        return handler(schema)


class PasswordLinksFeature(BaseModel):
    news: bool


class _DescribedOnceThePageIsOpen:
    """Leaves ``first_page`` out of the API description while its gate is closed."""

    def __get_pydantic_json_schema__(self, schema, handler):
        if not first_page.FIRST_PAGE_READY:
            raise PydanticOmit
        return handler(schema)


class FeaturesResponse(BaseModel):
    """Frontend-facing feature availability flags."""

    channel_pictures: dict[str, str] = Field(default_factory=dict)
    ai_models_attention: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    people: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    password_links: PasswordLinksFeature | None = Field(default=None, exclude_if=lambda value: value is None)
    returned_work: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    # Each person's model and thinking time for a chat is kept here, not in their browser.
    chat_model_choice: Annotated[bool | None, DescribedOnceOpen(lambda: where_text_goes.WHERE_TEXT_GOES_READY)] = Field(default=None, exclude_if=lambda value: value is None)
    # The routes about the recipients of messages answer.
    where_text_goes: Annotated[bool | None, DescribedOnceOpen(lambda: where_text_goes.WHERE_TEXT_GOES_READY)] = Field(default=None, exclude_if=lambda value: value is None)
    customer_administration: CustomerAdministrationFeature = Field(default_factory=CustomerAdministrationFeature)
    connection_sign_in: ConnectionSignInFeature = Field(default_factory=ConnectionSignInFeature)
    file_browser: FileBrowserFeature
    shared_conversations: SharedConversationsFeature = Field(default_factory=SharedConversationsFeature)
    storage_spaces: StorageSpacesFeature = Field(default_factory=StorageSpacesFeature)
    accounts: AccountsFeature = Field(default_factory=AccountsFeature)
    agent_instances: AgentInstancesFeature = Field(default_factory=AgentInstancesFeature)
    people_search: Literal["name_or_address", "prefix", "exact"] = "exact"
    agents_api: AgentsApiFeature
    browser_control: BrowserControlFeature
    mcp_tasks: McpTasksFeature
    subagent_batches: SubagentBatchesFeature
    conversation_references: ConversationReferencesFeature
    knowledge_base: KnowledgeBaseFeature
    ui: UiFeature
    branding: BrandingFeature
    telegram: TelegramFeature | None = None
    first_page: Annotated[bool, _DescribedOnceThePageIsOpen()] = Field(default=False, exclude_if=lambda value: not value)
    scheduled_tasks: ScheduledTasksFeature
    synth_tasks: Annotated[bool, DescribedOnceOpen(lambda: timed_tasks.SYNTH_TASKS_READY)] = Field(default=False, exclude_if=lambda value: not value)
    synth_start: Annotated[bool, DescribedOnceOpen(lambda: synth_start.SYNTH_START_READY)] = Field(default=False, exclude_if=lambda value: not value)
    thread_activity: ThreadActivityFeature
    run_inputs: bool = False
    message_search: bool = False
    voice_input: VoiceInputFeature = Field(default_factory=VoiceInputFeature)


@router.get(
    "/features",
    response_model=FeaturesResponse,
    summary="List Feature Flags",
    description="Report which optional features are available, so the frontend can gate UI before issuing requests.",
)
async def list_features(request: Request, response: Response, config: AppConfig = Depends(get_config)) -> FeaturesResponse:
    """Return availability of optional frontend features."""
    browser = browser_capability(config)
    from deerflow.config.product_identity import identity_for

    try:
        identity = await run_file_io(identity_for, config)
    except ValueError:
        raise HTTPException(503, "Service identity unavailable") from None
    actor = await resolve_customer_management_actor(request)
    administrator = actor.administrator is True
    provider = identity["provider"]
    from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
    from app.gateway.provider_keys.model_notices import in_memory

    own_session = administrator and getattr(request.state, "auth_source", None) == AUTH_SOURCE_SESSION
    attention = in_memory(config).asks() if own_session else None
    if attention is False and (search := getattr(request.app.state, "search_service", None)) is not None:
        attention = search.needs_attention()
    response.headers.update({"Cache-Control": "private, no-store", "Vary": "Cookie, Authorization", "X-Content-Type-Options": "nosniff"})
    bundle = await run_file_io(configured_tenant_bundle, config.tenant_bundle.path)
    if not administrator:
        support = ProviderSupport()
    elif provider:
        support = ProviderSupport(display_name=provider["name"], support_url=provider["support_url"])
    else:
        from deerflow.config.identity_pack import selected

        support = ProviderSupport() if selected(config)[0].owns_provider else ProviderSupport(display_name=bundle.provider_name, support_url=bundle.support_url)
    subagent_batch_worker_running = bool(getattr(request.app.state, "subagent_batches_available", False))
    storage, accounts, instances = await _storage_features(request, config)
    sharing = SharedConversationsFeature()
    try:
        if await run_file_io(local_registration_open):
            people_search = "exact"
        elif not config.auth.local.enabled or (config.auth.oidc.enabled and config.auth.oidc.providers):
            people_search = "name_or_address"
        else:
            people_search = "prefix"
    except Exception:
        logger.exception("People-search availability could not be read")
        people_search = "exact"
    voice = getattr(config, "voice_input", None)
    catalog = getattr(getattr(config, "channel_connections", None), "_catalog", None)
    news = await password_links.news_for(request)
    return FeaturesResponse(
        ai_models_attention=attention,
        # Its routes answer an administrator's own session only.
        people=True if people_page.PEOPLE_PAGE_READY and own_session else None,
        password_links=None if news is None else PasswordLinksFeature(news=news),
        returned_work=await _returned_work(request),
        chat_model_choice=True if chat_model_choice.offered(request) else None,
        where_text_goes=True if where_text_goes.WHERE_TEXT_GOES_READY else None,
        channel_pictures=catalog.urls if catalog else {},
        voice_input=VoiceInputFeature(enabled=True, max_audio_bytes=voice.max_audio_bytes, max_duration_seconds=voice.max_duration_seconds) if voice is not None and composer_voice_allowed(request) else VoiceInputFeature(),
        shared_conversations=sharing,
        file_browser=FileBrowserFeature.for_storage(storage, instances),
        storage_spaces=storage,
        accounts=accounts,
        agent_instances=instances,
        people_search=people_search,
        message_search=available_message_search_provider(request) is not None,
        customer_administration=await _customer_administration_feature(request, config, actor=actor),
        run_inputs=getattr(getattr(request.app.state, "run_manager", None), "input_store", None) is not None,
        agents_api=AgentsApiFeature(enabled=config.agents_api.enabled),
        telegram=telegram_feature(request.app, config),
        first_page=first_page.FIRST_PAGE_READY,
        connection_sign_in=await _connection_sign_in(request),
        browser_control=BrowserControlFeature(enabled=browser.available),
        # MCP task bindings and the submitter are startup-scoped. Report the
        # capability that actually started rather than a hot-reloaded config
        # value that would require a Gateway restart to take effect.
        mcp_tasks=McpTasksFeature(enabled=bool(getattr(request.app.state, "mcp_tasks_available", False))),
        subagent_batches=SubagentBatchesFeature(
            # Keep the historical `enabled` field as a compatibility alias
            # while exposing read persistence independently from execution.
            # A stopped/disabled worker must not hide durable history/export.
            enabled=subagent_batch_worker_running,
            repository_available=getattr(request.app.state, "subagent_batch_repo", None) is not None,
            worker_running=subagent_batch_worker_running,
            max_running=configured_subagent_max_running(),
        ),
        # Same predicate as run admission (``prepare_conversation_reader``), read
        # through ``get_config`` so enabling the tool in config.yaml shows up
        # without a restart. A UI with no entry point still needs no change here.
        conversation_references=ConversationReferencesFeature(
            enabled=conversation_references_enabled(config),
            max_references=MAX_CONVERSATION_REFERENCES,
        ),
        knowledge_base=KnowledgeBaseFeature(
            scope_selection_enabled=_knowledge_scope_selection_enabled(config, getattr(request.app.state, "extensions", None)),
        ),
        scheduled_tasks=_scheduled_tasks_feature(request, config),
        synth_tasks=timed_tasks.SYNTH_TASKS_READY,
        synth_start=synth_start.SYNTH_START_READY,
        # Startup-scoped: the read repository exists only with SQL persistence.
        thread_activity=ThreadActivityFeature(available=thread_activity_available(request.app.state)),
        # Presentation the frontend cannot decide for itself: the profile is
        # the deployment's choice and the starters are its words. Read through
        # `get_config`, so an edit reaches the next page load; the bundle is
        # read from disk the same way, so an operator's edit there does too.
        ui=_ui_feature(config.ui, bundle, administrator=administrator),
        branding=BrandingFeature(
            company_name=bundle.company_name,
            colors=BrandColors(primary=bundle.primary, secondary=bundle.secondary),
            has_logo=bundle.logo is not None,
            provider=support,
        ),
    )


async def _feature_owner(request):
    from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_INTERNAL, AUTH_SOURCE_SESSION

    source = getattr(request.state, "auth_source", None)
    if source == AUTH_SOURCE_INTERNAL:
        return get_trusted_internal_owner_user_id(request)
    if source in (AUTH_SOURCE_SESSION, AUTH_SOURCE_AUTH_DISABLED):
        user = await get_current_user_from_request(request)
        return str(user.id) if getattr(user, "id", None) is not None else None
    return None


async def _returned_work(request) -> bool | None:
    """True while whoever asks has not read yet what works again since their account was turned on."""
    from app.gateway.auth import returned_work
    from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
    from app.gateway.deps import get_user_repo

    if not people_page.PEOPLE_PAGE_READY or getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION or (repository := get_user_repo()) is None:
        return None
    try:
        async with repository.sessions() as session:
            return True if await returned_work.read(session, str((await get_current_user_from_request(request)).id)) else None
    except (SQLAlchemyError, OSError) as error:
        logger.warning("What works again for an account could not be read (%s)", type(error).__name__)
        return None


async def _administrator(app, owner) -> bool:
    from deerflow.agent_instances.company import administers
    from deerflow.agent_instances.service import AgentInstances
    from deerflow.spaces.contract import PrincipalRef

    service = getattr(app.state, "agent_instances", None)
    return owner is not None and isinstance(service, AgentInstances) and await administers(service, PrincipalRef("human", owner))


def _unassigned(files, seats, unverified):
    """Anyone signed in is counted, so a seat can only be what is missing past the limit."""
    if files.assignable_slots("user", unverified=unverified):
        return "not-assigned"
    if seats.free < 0:
        return "no-seat"
    return "fault" if files.failed_slots("user", unverified=unverified) else "not-assigned"


async def _storage_features(request, config):
    from app.gateway import storage_spaces as ss

    app = request.app
    try:
        state = await ss.storage_state(app)
        if state.state == "off":
            return StorageSpacesFeature(), AccountsFeature(), AgentInstancesFeature()
        files = app.state.storage_spaces
        execution = await ss.execution_state(app)
        counts = {kind: await ss.allowance(app, kind) for kind in ("user", "synth")}
        owner = await _feature_owner(request)
        mine, own = 0, "ready"
        if owner is not None:
            async with files.registry._sf() as session:
                # The synths this person owns that are not deleted; ownerless synths count toward nobody.
                mine = await session.scalar(select(func.count()).select_from(AgentInstanceRow).where(AgentInstanceRow.owner_id == owner, AgentInstanceRow.status.in_(NOT_DELETED)))
                link = await session.get(StorageFeatureLinkRow, ("hm.user-space", "human:" + owner))
                space_id = link.space_id if link is not None else None
            if state.state not in ("off", "unavailable"):
                if space_id is None:
                    own = _unassigned(files, counts["user"], app.state.agent_execution.unverified)
                else:
                    own = "ready" if await files.binding_verified(space_id) else "unverified"
        storage = StorageSpacesFeature(enabled=True, backend="fixed-ext4", editor_concurrency="shared", user_spaces=files.user_spaces, state=state.state, reason=state.reason, own=own)
        accounts = AccountsFeature(seats=SeatCount(allowed=counts["user"].allowed, in_use=counts["user"].in_use))
        instances = AgentInstancesFeature(
            enabled=config.agents_api.enabled,
            administrator=config.agents_api.enabled and await _administrator(app, owner),
            connections=config.agents_api.enabled and getattr(getattr(config, "agent_connections", None), "enabled", False) is True,
            execution=execution.execution,
            reason=execution.reason,
            synths=SynthAllowance(per_user=config.agents_api.synths_per_user, allowed=counts["synth"].allowed_key, in_use=counts["synth"].in_use, mine=mine),
        )
        return storage, accounts, instances
    except Exception:
        logger.exception("Storage and agent availability could not be read")
        return StorageSpacesFeature(state="unavailable"), AccountsFeature(), AgentInstancesFeature()


def _ui_feature(ui: UiConfig, bundle: TenantBundle, *, administrator: bool) -> UiFeature:
    """The workspace presentation: the bundle's starters where it has a usable list, else the config's."""
    starters = ui.starters if bundle.starters is None else bundle.starters
    technical = administrator and ui.technical_screens
    return UiFeature(
        technical_screens=technical,
        profile="developer" if technical else "business",
        about_markdown=ui.about_markdown if administrator else None,
        starters=[UiStarter(id=starter.id, title=starter.title, prompt=starter.prompt) for starter in starters],
    )


def _scheduled_tasks_feature(request: Request, config: AppConfig) -> ScheduledTasksFeature:
    # Repository and service are startup-scoped (same rationale as mcp_tasks):
    # report what this process actually started.
    state = request.app.state
    service = getattr(state, "scheduled_task_service", None)
    running = bool(getattr(service, "is_running", False))
    scheduler = getattr(config, "scheduler", None)
    repository = getattr(state, "scheduled_task_repo", None)
    repository_available = repository is not None
    limit = getattr(repository, "max_active_tasks_per_user", None)
    if not isinstance(limit, int):
        limit = getattr(scheduler, "max_active_tasks_per_user", DEFAULT_MAX_ACTIVE_TASKS_PER_USER)
    return ScheduledTasksFeature(
        available=repository_available,
        running=running,
        tool_enabled=running and scheduler_tools_enabled(config),
        min_interval_seconds=int(getattr(scheduler, "min_once_delay_seconds", 60)),
        max_active_tasks_per_user=limit,
        group_notifications=repository_available and bool(getattr(getattr(config, "channel_connections", None), "enabled", False)),
    )


def _knowledge_scope_selection_enabled(config: AppConfig, extensions=None) -> bool:
    """Selection UI requires both a catalog and dataset filtering."""
    settings = config.knowledge_base
    if not settings.enabled or not settings.scope_selection_enabled:
        return False
    capabilities = get_knowledge_capabilities(config, extensions=extensions)
    return capabilities.supports("catalog") and capabilities.supports("dataset_filter")
