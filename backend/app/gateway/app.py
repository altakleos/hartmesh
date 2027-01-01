import asyncio
import gc
import logging
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import ExitStack, asynccontextmanager, suppress
from datetime import UTC, datetime
from typing import Any

from deerflow_extension_api import (
    EXTENSION_PLUGIN_AUTHZ_RESOLVER_ASYNC_KEY,
    EXTENSION_PLUGIN_AUTHZ_RESOLVER_KEY,
    EXTENSION_PRINCIPAL_RESOLVER_KEY,
    RUN_EVIDENCE_READER_RESOLVER_KEY,
    ExtensionPrincipal,
)
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app.gateway import first_page
from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL, AUTH_SOURCE_PAT, warn_if_auth_disabled_enabled
from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.browser_capability import ensure_browser_runtime_available
from app.gateway.config import get_gateway_config
from app.gateway.csrf_middleware import CORS_EXPOSED_HEADERS, CSRFMiddleware, get_configured_cors_origins
from app.gateway.deps import langgraph_runtime, multi_process_deployment
from app.gateway.health import READINESS_CHECKPOINTER_CONFIG_ATTR, READINESS_PROVISIONER_URL_ATTR, readiness_payload
from app.gateway.page_framing import PageFramingMiddleware
from app.gateway.routers import (
    account_export,
    agent_home,
    agent_instances,
    agent_work,
    agents,
    artifacts,
    assistants_compat,
    auth,
    branding,
    browser,
    capabilities,
    channel_connections,
    channels,
    connections,
    console,
    continued_conversations,
    conversation_files,
    features,
    feedback,
    file_browser,
    files,
    github_webhooks,
    human_input,
    im_notification_preferences,
    input_polish,
    integrations,
    knowledge,
    mcp,
    mcp_tasks,
    memory,
    models,
    own_words,
    password_links,
    people,
    personal_mcp,
    plugins,
    product,
    project_documents,
    project_thread_files,
    projects,
    provider_keys,
    run_delivery,
    run_output,
    runs,
    scheduled_tasks,
    scheduler_state,
    search,
    service_questions,
    shared,
    skill_mutations,
    skills,
    slack_app,
    spaces,
    subagent_batches,
    subagents,
    suggestions,
    synth_files,
    synth_tasks,
    thread_activity,
    thread_export,
    thread_runs,
    thread_workspace,
    threads,
    trash,
    uploads,
    user_preferences,
    voice_input,
)
from app.gateway.routers import first_page as first_page_routes
from app.gateway.trace_middleware import TraceMiddleware
from app.telegram_bots.router import router as telegram_bots_router
from deerflow.config import app_config as deerflow_app_config
from deerflow.logging_config import DEFAULT_LOG_DATE_FORMAT, DEFAULT_LOG_FORMAT, configure_logging
from deerflow.sandbox.sandbox_provider import get_sandbox_provider, hold_sandbox_shutdown_ownership
from deerflow.tracing.monocle import setup_monocle_tracing_if_enabled
from deerflow.uploads.manager import cleanup_stale_upload_staging_files
from deerflow.utils.file_io import await_drained
from deerflow.utils.task_end import end_tasks

AppConfig = deerflow_app_config.AppConfig
get_app_config = deerflow_app_config.get_app_config

# Default logging; lifespan overrides from config.yaml log_level.
logging.basicConfig(
    level=logging.INFO,
    format=DEFAULT_LOG_FORMAT,
    datefmt=DEFAULT_LOG_DATE_FORMAT,
)

logger = logging.getLogger(__name__)

# Grace budget (seconds) lifespan shutdown hooks get for ordinary completion.
# Hooks that own uncancellable executor work may spend additional time draining
# already-started work after cancellation rather than detach it from teardown.
_SHUTDOWN_HOOK_TIMEOUT_SECONDS = 5.0

# The retrieval index is derived state, so shutdown only waits briefly for its
# startup rebuild. The canonical memory flush keeps its full configured budget.
_RETRIEVAL_WARM_SHUTDOWN_TIMEOUT_SECONDS = 1.0


async def _shutdown_channel_services(app: FastAPI, supervisor) -> None:
    """Drain channels between Telegram's two shutdown phases, even on failure."""
    cancelled = None
    try:
        # Stop the notification delivery worker BEFORE the channel service: it
        # sends through running channels, so letting channels die first would
        # turn every in-flight delivery into a spurious failure/retry.
        if getattr(app.state, "notification_delivery_worker", None) is not None:
            try:
                await asyncio.wait_for(
                    app.state.notification_delivery_worker.stop(),
                    timeout=_SHUTDOWN_HOOK_TIMEOUT_SECONDS,
                )
            except TimeoutError:
                logger.warning(
                    "Notification delivery worker shutdown exceeded %.1fs; proceeding with worker exit.",
                    _SHUTDOWN_HOOK_TIMEOUT_SECONDS,
                )
            except asyncio.CancelledError as error:
                cancelled = error
            except Exception:
                logger.exception("Failed to stop notification delivery worker")
        if supervisor is not None:
            try:
                await supervisor.begin_shutdown()
            except asyncio.CancelledError as error:
                cancelled = error
            except Exception as error:
                logger.warning("Failed to begin Telegram shutdown (%s)", type(error).__name__)
            finally:
                start_task = getattr(app.state, "telegram_bots_start", None)
                if start_task is not None:
                    if not start_task.done():
                        start_task.cancel()
                    await asyncio.gather(start_task, return_exceptions=True)
    finally:
        try:
            from app.channels.service import stop_channel_service

            try:
                await asyncio.wait_for(stop_channel_service(), timeout=_SHUTDOWN_HOOK_TIMEOUT_SECONDS)
            except TimeoutError:
                logger.warning("Channel service shutdown exceeded %.1fs; proceeding with worker exit.", _SHUTDOWN_HOOK_TIMEOUT_SECONDS)
            except asyncio.CancelledError as error:
                cancelled = error
            except Exception:
                logger.exception("Failed to stop channel service")
        finally:
            if supervisor is not None:
                stop_waiter = asyncio.create_task(supervisor.stop(), name="telegram-supervisor-stop-waiter")
                try:
                    await asyncio.wait_for(stop_waiter, timeout=_SHUTDOWN_HOOK_TIMEOUT_SECONDS)
                except TimeoutError:
                    if stop_waiter.cancelled():
                        logger.warning("Telegram shutdown exceeded %.1fs; retiring future latch retries and draining owned cleanup.", _SHUTDOWN_HOOK_TIMEOUT_SECONDS)
                        try:
                            await supervisor.drain_after_stop_timeout()
                        except asyncio.CancelledError as error:
                            cancelled = error
                        except Exception as error:
                            logger.warning("Failed to drain Telegram supervisor (%s)", type(error).__name__)
                    else:
                        # A completed stop may itself raise TimeoutError. Only
                        # expiration of our grace retires future latch retries.
                        logger.warning("Failed to stop Telegram supervisor (TimeoutError)")
                except asyncio.CancelledError as error:
                    cancelled = error
                except Exception as error:
                    logger.warning("Failed to stop Telegram supervisor (%s)", type(error).__name__)
    if cancelled is not None:
        raise cancelled


def refuse_summaries_on_storage_spaces(startup_config) -> None:
    """Refuse project summaries on Storage Spaces instead of degrading silently.

    Summary generation reads project documents from the legacy per-user paths,
    outside the ``hm.projects`` storage feature, and writes summaries without
    an effect mark. On Storage Spaces it would summarise bytes the placement
    does not own and leave an unaccounted write.
    """
    spaces = getattr(getattr(startup_config, "storage_spaces", None), "enabled", False) is True
    summaries = getattr(getattr(startup_config, "projects", None), "summaries_enabled", False) is True
    if spaces and summaries:
        raise RuntimeError("projects.summaries_enabled is not supported with storage_spaces.enabled; turn summaries off")


@asynccontextmanager
async def _channel_services_lifetime(app: FastAPI, startup_config, *, credentials_cipher=None):
    """Own acquired channels across all subsequent startup, serving and cleanup."""
    channel_service = None
    supervisor = None
    try:
        try:
            from app.channels.service import start_channel_service
            from app.channels.slack_line import LineService

            channel_service = await start_channel_service(
                startup_config,
                get_stream_bridge=lambda: getattr(app.state, "stream_bridge", None),
                credentials_cipher=credentials_cipher,
                # channels.leader_lease: auto follows the same multi-process
                # signal the startup gate used; the lease owner is this
                # instance's run worker id, so lease and run logs line up.
                multi_process=multi_process_deployment(startup_config),
                lease_owner_id=getattr(getattr(app.state, "run_manager", None), "worker_id", None),
                slack_line_service=LineService.of(getattr(app.state, "connection_service", None)),
            )
            logger.info("Channel service started: %s", channel_service.get_status())
        except Exception:
            logger.exception("No IM channels configured or channel service failed to start")

        # A missing section has no Telegram state, tasks or log configuration.
        if "telegram_bots" in (getattr(startup_config, "model_extra", None) or {}):
            from app.telegram_bots.config import load_config
            from app.telegram_bots.supervisor import TelegramSupervisor

            supervisor = TelegramSupervisor(app, config=load_config(startup_config), channel_service=channel_service)
            app.state.telegram_bots = supervisor
            await supervisor.check()
            app.state.telegram_bots_start = asyncio.create_task(supervisor.start(), name="telegram-bots-start")
        yield channel_service
    finally:
        preserving_failure = sys.exc_info()[0] is not None
        try:
            await await_drained(_shutdown_channel_services(app, supervisor))
        except BaseException:
            if not preserving_failure:
                raise


def _installed_plugin_namespace(request: Request, namespace: str) -> bool:
    """True when *namespace* is a plugin installed for this app instance."""
    state = getattr(getattr(request, "app", None), "state", None)
    loaded = getattr(state, "extensions", None)
    for _, plugin in getattr(loaded, "plugins", ()):
        if plugin.namespace == namespace:
            return True
    return False


def _resolve_extension_plugin_management(request: Request, namespace: str, scope: str = "read") -> bool | None:
    """Answer a contributed route's ``plugin_management`` question (sync callers).

    ``None`` means the host cannot answer — an unknown plugin or an anonymous
    caller — and the public helper turns that into a denial. ``True``/``False``
    are decisions: ``True`` when active delegation and caller authority allow
    the operation and optional authorization permits it, and
    ``False`` for a policy denial or a configuration that cannot be read (that
    resolution layer is fail-closed).

    Runs in the caller's thread: a FastAPI ``def`` endpoint is executed in the
    thread pool, which is where a synchronous caller legitimately lives. An
    async endpoint must use :func:`_resolve_extension_plugin_management_async`.
    """
    from deerflow_extension_api.auth import resolve_principal

    from app.gateway.authz import _PluginAuthorizationUnavailable, resolve_plugin_authorization
    from app.gateway.customer_administration import plugin_management_admitted
    from deerflow.authz.plugin_authz import PluginAuthorizationError, enforce_plugin_management

    if not _installed_plugin_namespace(request, namespace):
        return None
    if resolve_principal(request) is None:
        return None
    if not plugin_management_admitted(request):
        return False
    try:
        provider, principal, app_config = resolve_plugin_authorization(request)
    except _PluginAuthorizationUnavailable as unavailable:
        return not unavailable.fail_closed
    if provider is None:
        return True
    if principal is None:
        return None
    try:
        enforce_plugin_management(
            principal=principal,
            app_config=app_config,
            namespace=namespace,
            write=scope == "write",
            provider=provider,
        )
    except PluginAuthorizationError:
        return False
    return True


async def _resolve_extension_plugin_management_async(request: Request, namespace: str, scope: str = "read") -> bool | None:
    """Async counterpart of :func:`_resolve_extension_plugin_management`."""
    from deerflow_extension_api.auth import resolve_principal

    from app.gateway.authz import _PluginAuthorizationUnavailable, aresolve_plugin_authorization
    from app.gateway.customer_administration import plugin_management_admitted
    from deerflow.authz.plugin_authz import PluginAuthorizationError, aenforce_plugin_management

    if not _installed_plugin_namespace(request, namespace):
        return None
    if resolve_principal(request) is None:
        return None
    if not plugin_management_admitted(request):
        return False
    try:
        provider, principal, app_config = await aresolve_plugin_authorization(request)
    except _PluginAuthorizationUnavailable as unavailable:
        return not unavailable.fail_closed
    if provider is None:
        return True
    if principal is None:
        return None
    try:
        await aenforce_plugin_management(
            principal=principal,
            app_config=app_config,
            namespace=namespace,
            write=scope == "write",
            provider=provider,
        )
    except PluginAuthorizationError:
        return False
    return True


async def _ensure_admin_user(app: FastAPI) -> None:
    """Startup hook: handle first boot and migrate orphan threads otherwise.

    After admin creation, migrate orphan threads from the LangGraph
    store (metadata.user_id unset) to the admin account. This is the
    "no-auth → with-auth" upgrade path: users who ran DeerFlow without
    authentication have existing LangGraph thread data that needs an
    owner assigned.
        First boot (no admin has ever existed):
            - Does NOT create any user accounts automatically.
            - The operator must visit ``/setup`` to create the first admin.

    Subsequent boots (admin already exists):
      - Runs the one-time "no-auth → with-auth" orphan thread migration for
        existing LangGraph thread metadata that has no user_id.

    No SQL persistence migration is needed: the four user_id columns
    (threads_meta, runs, run_events, feedback) only come into existence
    alongside the auth module via create_all, so freshly created tables
    never contain NULL-owner rows.
    """
    from app.gateway.deps import get_local_provider
    from deerflow.persistence.engine import get_session_factory

    try:
        provider = get_local_provider()
    except RuntimeError:
        # Auth persistence may not be initialized in some test/boot paths.
        # Skip admin migration work rather than failing gateway startup.
        logger.warning("Auth persistence not ready; skipping admin bootstrap check")
        return

    if get_session_factory() is None:
        return

    if not await provider.administrator_has_existed():
        logger.info("=" * 60)
        logger.info("  First boot detected — no admin account exists.")
        logger.info("  Visit /setup to complete admin account creation.")
        logger.info("=" * 60)
        return

    # Run orphan thread migration for any LangGraph thread metadata that
    # pre-dates the auth module. A deleted administrator is given nothing.
    admin = await provider.first_administrator()
    if admin is None:
        return

    admin_id = str(admin.id)

    # LangGraph store orphan migration — non-fatal.
    # This covers the "no-auth → with-auth" upgrade path for users
    # whose existing LangGraph thread metadata has no user_id set.
    store = getattr(app.state, "store", None)
    if store is not None:
        try:
            migrated = await _migrate_orphaned_threads(store, admin_id)
            if migrated:
                logger.info("Migrated %d orphan LangGraph thread(s) to admin", migrated)
        except Exception:
            logger.exception("LangGraph thread migration failed (non-fatal)")


async def _iter_store_items(store, namespace, *, page_size: int = 500):
    """Paginated async iterator over a LangGraph store namespace.

    Replaces the old hardcoded ``limit=1000`` call with a cursor-style
    loop so that environments with more than one page of orphans do
    not silently lose data. Terminates when a page is empty OR when a
    short page arrives (indicating the last page).
    """
    offset = 0
    while True:
        batch = await store.asearch(namespace, limit=page_size, offset=offset)
        if not batch:
            return
        for item in batch:
            yield item
        if len(batch) < page_size:
            return
        offset += page_size


async def _migrate_orphaned_threads(store, admin_user_id: str) -> int:
    """Migrate LangGraph store threads with no user_id to the given admin.

    Uses cursor pagination so all orphans are migrated regardless of
    count. Returns the number of rows migrated.
    """
    migrated = 0
    async for item in _iter_store_items(store, ("threads",)):
        metadata = item.value.get("metadata", {})
        if not metadata.get("user_id"):
            metadata["user_id"] = admin_user_id
            item.value["metadata"] = metadata
            await store.aput(("threads",), item.key, item.value)
            migrated += 1
    return migrated


async def _warm_memory_retrieval(manager) -> None:
    """Rebuild the derived retrieval index without delaying Gateway readiness."""
    try:
        rebuilt = await asyncio.to_thread(manager.warm_retrieval)
        if rebuilt:
            logger.info("Memory retrieval warm-up finished")
        else:
            logger.warning("Memory retrieval index rebuild failed; scoped searches will retry lazily")
    except Exception as exc:
        logger.warning("Memory retrieval index rebuild skipped (%s)", type(exc).__name__)


async def _shutdown_runs_and_memory(app: FastAPI, *, drain_runs: Callable[[], Awaitable[None]] | None, retrieval_warm_finished: bool) -> None:
    """Drain the runs, then save and close memory, whatever became of the drain."""
    if drain_runs is not None:
        try:
            await drain_runs()
        except Exception as exc:
            # The runtime raises it again when it exits.
            logger.error("Failed to drain in-flight runs before memory shutdown (%s)", type(exc).__name__)

    # A finishing run still tells extensions of the system's model calls. Those
    # made while memory is written would come back to a loop that is about to end.
    try:
        from deerflow.extensions.notify import suspend_extension_system_observations

        suspend_extension_system_observations()
    except Exception:
        logger.debug("Failed to suspend extension system observations (non-fatal)", exc_info=True)

    await _shutdown_memory_backend(
        retrieval_warm_finished=retrieval_warm_finished,
        # Read only now, as the last run may have been the first to need it.
        instance_memory=getattr(getattr(app.state, "agent_instances", None), "memory_service", None),
    )


async def _shutdown_memory_backend(*, retrieval_warm_finished: bool, instance_memory=None) -> None:
    """Resolve, drain, and close memory within the caller's cancellation shield.

    Backend ``close()`` overrides must be quick or internally bounded: unlike
    ``shutdown_flush``, close has no host timeout and is drained even on cancellation.
    """
    try:
        app_cfg: AppConfig = await asyncio.to_thread(get_app_config)
    except Exception as exc:
        logger.error("Failed to flush memory queue on shutdown due to unreadable or invalid shutdown configuration (%s)", type(exc).__name__)
        return

    manager = None
    try:
        import time

        flush_deadline = time.monotonic() + app_cfg.memory.shutdown_flush_timeout_seconds
        if instance_memory is not None:
            completed = await asyncio.to_thread(instance_memory.shutdown_flush, app_cfg.memory.shutdown_flush_timeout_seconds)
            if not completed:
                logger.warning("Instance memory shutdown left unfinished extraction; its scope is retired")
        if app_cfg.memory.enabled:
            from deerflow.agents.memory import get_memory_manager

            manager = await asyncio.to_thread(get_memory_manager)
            flush_timeout = max(0, flush_deadline - time.monotonic()) if instance_memory is not None else app_cfg.memory.shutdown_flush_timeout_seconds
            completed = await asyncio.to_thread(manager.shutdown_flush, flush_timeout)
            if completed:
                logger.info("Memory queue flush completed within %.1fs", flush_timeout)
            else:
                logger.warning(
                    "Memory queue flush did not finish saving everything (budget %.1fs); remaining updates may be lost",
                    flush_timeout,
                )
    except Exception as exc:
        logger.error("Failed to flush memory queue on shutdown (%s)", type(exc).__name__)
    finally:
        close = getattr(manager, "close", None)
        if callable(close) and retrieval_warm_finished:
            try:
                await asyncio.to_thread(close)
            except Exception as exc:
                logger.error("Failed to close memory backend on shutdown (%s)", type(exc).__name__)


async def _run_startup_trash_sweep(app: FastAPI, startup_config) -> None:
    """One trash retention sweep at gateway startup (Phase-2 spec §8.3).

    Runs beside the lazy trigger on the trash listing — no daemon, no
    scheduler (§15.9). Sweeps every user (``user_id=None``) with the
    configured retention window, including the full reconciliation. A sweep
    failure is logged and never blocks gateway readiness; on shutdown the
    lifespan gives it a bounded graceful-completion budget, then cancels an
    overrun while draining any already-started file reconciliation before
    teardown continues.
    """
    try:
        from deerflow.config.paths import get_paths
        from deerflow.config.projects_config import ProjectsConfig
        from deerflow.projects.trash import run_trash_retention_sweep

        project_document_repo = getattr(app.state, "project_document_repo", None)
        if project_document_repo is None:
            return
        projects_config = getattr(startup_config, "projects", None)
        retention_days = projects_config.trash_retention_days if projects_config is not None else ProjectsConfig().trash_retention_days
        sweep_report = await run_trash_retention_sweep(project_document_repo, get_paths(), retention_days=retention_days, user_id=None)
        if sweep_report.purged or sweep_report.orphans_removed or sweep_report.staging_removed or sweep_report.content_missing:
            logger.info(
                "Trash retention sweep: purged=%d failures=%d orphans=%d staging=%d content_missing=%d",
                sweep_report.purged,
                sweep_report.purge_failures,
                sweep_report.orphans_removed,
                sweep_report.staging_removed,
                len(sweep_report.content_missing),
            )
    except Exception:
        logger.warning("Trash retention sweep skipped", exc_info=True)


async def _shutdown_startup_trash_sweep(app: FastAPI) -> None:
    """Grace-budgeted shutdown for the background startup sweep (§8.3).

    Waits ``_SHUTDOWN_HOOK_TIMEOUT_SECONDS`` for graceful completion, then
    cancels an overrun. That budget is not a hard upper bound for this hook:
    reconciliation runs in executor threads that cannot be safely killed, so
    cancellation drains any already-started filesystem worker before returning.
    This keeps the sweep's file ownership intact until the teardown below can
    safely dispose the document repo and DB engine.
    """
    task = getattr(app.state, "startup_trash_sweep_task", None)
    if task is None or task.done():
        return
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=_SHUTDOWN_HOOK_TIMEOUT_SECONDS)
    except TimeoutError:
        # Cancellation prevents later sweep stages from starting, but an
        # executor-backed reconciliation that already started drains before
        # ``CancelledError`` reaches this task. The final await may therefore
        # exceed the graceful-completion budget; detaching that worker would
        # reintroduce teardown/file-mutation overlap. A ``cancel()`` that
        # returns False means the sweep finished inside the window between the
        # deadline firing and this call — report that as the late finish it is.
        cancelled = task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        if cancelled:
            logger.warning(
                "Startup trash sweep exceeded %.1fs during shutdown; cancelled and drained before proceeding with worker exit.",
                _SHUTDOWN_HOOK_TIMEOUT_SECONDS,
            )
        else:
            logger.info(
                "Startup trash sweep finished just after the %.1fs shutdown budget; proceeding with worker exit.",
                _SHUTDOWN_HOOK_TIMEOUT_SECONDS,
            )
    except Exception:
        logger.exception("Startup trash sweep failed during shutdown")


async def _shutdown_scheduled_task_service(app: FastAPI) -> None:
    """Bound scheduler stop so a stuck poll cannot block Gateway exit.

    ``asyncio.wait_for`` cancels the ``stop()`` coroutine at the deadline.
    If the scheduler is already stuck inside an iteration, its owned poll task
    may remain pending until event-loop teardown; this helper bounds Gateway
    shutdown latency rather than promising completion of stuck scheduler work.
    """
    service = getattr(app.state, "scheduled_task_service", None)
    if service is None:
        return
    try:
        await asyncio.wait_for(service.stop(), timeout=_SHUTDOWN_HOOK_TIMEOUT_SECONDS)
    except TimeoutError:
        logger.warning(
            "Scheduled task service shutdown exceeded %.1fs; proceeding with worker exit.",
            _SHUTDOWN_HOOK_TIMEOUT_SECONDS,
        )
    except Exception:
        logger.exception("Failed to stop scheduled task service")


async def _shutdown_subagent_batch_service(app: FastAPI) -> None:
    """Bound durable subagent batch stop so Gateway exit cannot hang forever."""
    service = getattr(app.state, "subagent_batch_service", None)
    if service is None:
        return
    app.state.subagent_batches_available = False
    try:
        await asyncio.wait_for(service.stop(), timeout=_SHUTDOWN_HOOK_TIMEOUT_SECONDS)
    except TimeoutError:
        logger.warning(
            "Subagent batch service shutdown exceeded %.1fs; proceeding with worker exit.",
            _SHUTDOWN_HOOK_TIMEOUT_SECONDS,
        )
    except Exception:
        logger.exception("Failed to stop subagent batch service")
    finally:
        from deerflow.subagents.batch_runtime import set_subagent_batch_submitter

        set_subagent_batch_submitter(None)


async def _load_credentials_cipher(startup_config: AppConfig):
    """Load the at-rest credentials cipher when an enabled feature stores credentials, else ``None``.

    Without ``DEER_FLOW_CREDENTIALS_KEY`` the first load creates
    ``{base_dir}/.credentials_key``, so it runs in a worker thread. The startup
    gate has already refused a malformed environment key; a key file that
    cannot be read or created leaves stored credentials unavailable (the
    behaviour before the key existed) instead of failing the Gateway.
    """
    from app.gateway.deps import credentials_key_consumers

    if not credentials_key_consumers(startup_config):
        return None
    from deerflow.config import credentials_key

    try:
        return await asyncio.to_thread(credentials_key.get_credentials_cipher)
    except Exception:
        logger.exception("Failed to load the credentials encryption key; stored channel connection credentials stay unavailable")
        return None


def _scheduled_task_notification_repos(startup_config: AppConfig, credentials_cipher=None):
    """Return ``(connection_repo, notification_repo)`` for the scheduled-run outbox (issue #4254).

    Both are None unless channel connections are enabled, because the completion
    hook resolves the task owner's bound IM identities through them.
    """
    connection_config = getattr(startup_config, "channel_connections", None)
    if connection_config is None or not getattr(connection_config, "enabled", False):
        return None, None

    from deerflow.persistence.channel_connections import ChannelConnectionRepository
    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.notification_deliveries import NotificationDeliveryRepository

    session_factory = get_session_factory()
    if session_factory is None:
        return None, None
    return ChannelConnectionRepository(session_factory, cipher=credentials_cipher), NotificationDeliveryRepository(session_factory)


async def _start_scheduled_task_notification_delivery(app: FastAPI, startup_config: AppConfig, notification_repo, connection_repo) -> None:
    """Start the delivery side of the scheduled-run outbox, or switch its enqueue side off.

    The scheduler only enqueues; this worker polls due rows and pushes them through
    the owning channel's proactive send path. Enqueue and delivery stay active
    together: writing outbox rows with no worker or channel service would leave a
    silent backlog, so the enqueue side is detached when delivery cannot start.
    """
    scheduled_task_service = getattr(app.state, "scheduled_task_service", None)
    if scheduled_task_service is None or notification_repo is None:
        return

    from app.channels.service import get_channel_service

    channel_service = get_channel_service()
    if channel_service is None:
        logger.warning("channel_connections.enabled but no channel service is running; disabling scheduled-task IM notification enqueue to avoid a write-only outbox")
        scheduled_task_service.detach_notification_outbox()
        return

    try:
        from app.scheduler.notification_delivery import NotificationDeliveryWorker
        from deerflow.access import tasks as task_access
        from deerflow.persistence.engine import get_session_factory
        from deerflow.persistence.run import RunRepository
        from deerflow.persistence.scheduled_task_runs.sql import run_reply_for_summary
        from deerflow.persistence.user.im_notifications import ImNotificationPreferencesRepository

        run_repo = RunRepository(get_session_factory())

        async def resolve_run_summary(run_id: str, user_id: str | None) -> str | None:
            # Scoped to the outbox row's owner so a stale row
            # can never pull another user's run content.
            row = await run_repo.get(run_id, user_id=user_id)
            return run_reply_for_summary(row.get("last_ai_message"), row.get("stop_reason")) if row else None

        async def resolve_human_input_pending(delivery: dict[str, Any]) -> bool | None:
            payload = delivery.get("payload") or {}
            thread_id = payload.get("thread_id")
            request_id = payload.get("request_id")
            owner_user_id = delivery.get("owner_user_id")
            if not isinstance(thread_id, str) or not thread_id:
                return False
            thread_store = getattr(app.state, "thread_store", None)
            if thread_store is not None and owner_user_id:
                thread_meta = await thread_store.get(thread_id, user_id=owner_user_id)
                if thread_meta is None:
                    return False
            checkpointer = getattr(app.state, "checkpointer", None)
            if checkpointer is None:
                return True
            from types import SimpleNamespace

            from app.gateway.context_usage import _load_checkpoint_messages
            from app.gateway.services import build_thread_checkpoint_state_accessor
            from deerflow.agents.human_input import extract_unanswered_human_input_request
            from deerflow.runtime.user_context import reset_current_user, set_current_user

            owner_token = set_current_user(SimpleNamespace(id=owner_user_id)) if isinstance(owner_user_id, str) and owner_user_id else None
            try:
                accessor, checkpoint_config = await build_thread_checkpoint_state_accessor(
                    SimpleNamespace(app=app, headers={}, state=SimpleNamespace(), cookies={}),
                    thread_id=thread_id,
                )
                messages = await _load_checkpoint_messages(accessor, checkpoint_config)
            finally:
                if owner_token is not None:
                    reset_current_user(owner_token)
            current_request = extract_unanswered_human_input_request(messages)
            if current_request is None:
                return False
            if isinstance(request_id, str) and request_id and current_request.get("request_id") != request_id:
                return False
            return True

        async def resolve_task_reader(delivery: dict[str, Any]) -> bool:
            payload = delivery.get("payload") or {}
            async with get_session_factory()() as session:
                # An older row names only its run.
                return await task_access.may_be_told(session, delivery.get("owner_user_id") or "", work_id=payload.get("work_id"), run_id=delivery.get("run_id"), group=payload.get("target_type") == "group")

        prefs_repo = ImNotificationPreferencesRepository(get_session_factory())
        worker = NotificationDeliveryWorker(
            delivery_repo=notification_repo,
            resolve_channel=channel_service.get_channel,
            delivery_allowed=getattr(channel_service, "delivery_allowed", None),
            resolve_run_summary=resolve_run_summary,
            # Delivery can run up to a day after enqueue; the worker re-checks
            # that the target is still one of the owner's connected identities.
            # Both repositories come from the same session factory, so the
            # connection repository is present whenever the outbox one is.
            resolve_connections=connection_repo.list_connections,
            # Under channels.leader_lease, rows for a provider whose transport
            # another instance holds are left to that instance.
            excluded_providers=getattr(channel_service, "notification_excluded_providers", None),
            resolve_notification_preferences=prefs_repo.get,
            resolve_notification_event_preferences=prefs_repo.get_event_preferences,
            resolve_human_input_pending=resolve_human_input_pending,
            resolve_task_reader=resolve_task_reader,
            poll_interval_seconds=startup_config.scheduler.poll_interval_seconds,
            # Language of notices whose owner has no UI language preference.
            default_locale=startup_config.channel_connections.notification_locale,
        )
        await worker.start()
    except Exception:
        scheduled_task_service.detach_notification_outbox()
        raise
    app.state.notification_delivery_worker = worker


@asynccontextmanager
async def _runtime_with_mcp_pool_shutdown(app: FastAPI, startup_config: AppConfig) -> AsyncGenerator[Callable[[], Awaitable[None]] | None, None]:
    """Close MCP transports and initialized sandboxes after runtime shutdown."""
    signal_handlers = ExitStack()
    try:
        ownership = getattr(getattr(startup_config, "sandbox", None), "ownership", None)
        if ownership is not None and ownership.redis_mode == "cluster":
            # Discover Redis slots before async request handlers can cold-start the provider.
            provider = await await_drained(asyncio.to_thread(get_sandbox_provider))
            signal_handlers.enter_context(provider.gateway_signal_handlers())
        async with langgraph_runtime(app, startup_config) as drain_runs:
            from app.gateway.redis_health import RequiredRedisReadiness

            app.state.redis_readiness = RequiredRedisReadiness(getattr(app.state, "stream_bridge", None), tenant_namespace=getattr(app.state, "redis_tenant_namespace", None))
            try:
                yield drain_runs
            finally:

                async def close_readiness_and_auth():
                    try:
                        await app.state.redis_readiness.close()
                    finally:
                        try:
                            await auth.close_auth_clients()
                        except Exception:
                            logger.warning("Failed to close authentication clients")

                await await_drained(close_readiness_and_auth())
    finally:
        try:
            # RunManager drains active graph tasks by the time langgraph_runtime exits.
            # Those tasks can still acquire new MCP sessions during earlier
            # shutdown hooks, so closing the pool inside the runtime leaves fresh
            # owner tasks and transports alive after the only close pass.
            try:
                from deerflow.mcp.session_pool import get_session_pool

                await asyncio.wait_for(
                    get_session_pool().close_all(),
                    timeout=_SHUTDOWN_HOOK_TIMEOUT_SECONDS,
                )
            except TimeoutError:
                logger.warning(
                    "MCP session pool shutdown exceeded %.1fs; proceeding with worker exit.",
                    _SHUTDOWN_HOOK_TIMEOUT_SECONDS,
                )
            except Exception:
                logger.exception("Failed to close MCP sessions")
        finally:
            # Lazy tool initialization may run off the main thread, where a
            # provider cannot install signal handlers. Close only the existing
            # provider after runtime shutdown and MCP teardown, without allocating.
            try:
                from deerflow.sandbox.sandbox_provider import shutdown_sandbox_provider

                await await_drained(asyncio.to_thread(shutdown_sandbox_provider))
            except Exception:
                logger.exception("Failed to shut down sandbox provider")
            finally:
                signal_handlers.close()


def _set_aside_start_objects(app: FastAPI) -> None:
    """Leave what the start loaded out of later full garbage collections.

    A full collection holds the event loop while it walks every tracked object, and
    finished runs ask for one as often as every ten seconds. Most objects are loaded
    at start and stay. Frozen objects in a reference cycle are never reclaimed, so
    only the served app does this, once.
    """
    if getattr(app.state, "freeze_start_objects", False):
        app.state.freeze_start_objects = False
        gc.collect()  # frozen garbage would stay for good
        gc.freeze()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Bind host policy to lifecycle work without carrying tokens across yield."""
    app.state.gateway_started_at = datetime.now(UTC)
    from app.gateway.customer_administration import customer_administration_host_scope
    from app.gateway.snapshot_shutdown import snapshot_lifetime
    from deerflow.runtime.customer_administration import capture_customer_administration_policy

    # The policy capture below is already a startup step that reads config, so
    # sandbox shutdown is claimed before it (the claim nests; see _lifespan_resources).
    with hold_sandbox_shutdown_ownership(), snapshot_lifetime(app):
        if getattr(app.state, "customer_administration_policy", None) is None:
            config = await asyncio.to_thread(get_app_config)
            app.state.customer_administration_policy = capture_customer_administration_policy(config)
        manager = _lifespan_resources(app)
        async with customer_administration_host_scope(app):
            await manager.__aenter__()
        try:
            _set_aside_start_objects(app)
            yield
        except BaseException:
            async with customer_administration_host_scope(app):
                suppressed = await manager.__aexit__(*sys.exc_info())
            if not suppressed:
                raise
        else:
            async with customer_administration_host_scope(app):
                await manager.__aexit__(None, None, None)


@asynccontextmanager
async def _lifespan_resources(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan handler."""
    # Claim sandbox shutdown before any startup step can build a provider: a
    # provider built on the event-loop thread would otherwise install SIGTERM/
    # SIGINT handlers that destroy every sandbox before uvicorn starts the run
    # drain. `_runtime_with_mcp_pool_shutdown` closes the provider afterwards.
    from app.gateway.routers._artifact_projection import projection_lifespan

    with hold_sandbox_shutdown_ownership():
        async with _gateway_lifespan(app), projection_lifespan(app):
            yield


@asynccontextmanager
async def _gateway_lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    entered_at = getattr(app.state, "gateway_started_at", None)
    if not isinstance(entered_at, datetime):
        entered_at = datetime.now(UTC)
    # Load config and check necessary environment variables at startup.
    # `startup_config` is a local snapshot used only for one-shot bootstrap
    # work (logging level, langgraph_runtime engines, channels). Request-time
    # config resolution always routes through `get_app_config()` in
    # `app/gateway/deps.py::get_config()` so `config.yaml` edits become
    # visible without a process restart. We deliberately do NOT cache this
    # snapshot on `app.state` to keep that contract enforceable.
    try:
        startup_config = get_app_config()
        from deerflow.runtime.customer_administration import capture_customer_administration_policy

        if getattr(app.state, "customer_administration_policy", None) is None:
            app.state.customer_administration_policy = capture_customer_administration_policy(startup_config)
        from deerflow.config.subagent_batches_config import SubagentBatchesConfig
        from deerflow.config.subagent_runtime_config import SubagentRuntimeConfig
        from deerflow.subagents.capacity import configure_subagent_execution_capacity

        subagent_runtime_config = getattr(startup_config, "subagent_runtime", None)
        if not isinstance(subagent_runtime_config, SubagentRuntimeConfig):
            subagent_runtime_config = SubagentRuntimeConfig()
        subagent_batches_config = getattr(startup_config, "subagent_batches", None)
        if not isinstance(subagent_batches_config, SubagentBatchesConfig):
            subagent_batches_config = SubagentBatchesConfig()
        configure_subagent_execution_capacity(subagent_runtime_config)
        configure_logging(startup_config)
        ensure_browser_runtime_available(startup_config)
        logger.info("Configuration loaded successfully")
        warn_if_auth_disabled_enabled()
    except Exception as e:
        error_msg = f"Failed to load configuration during gateway startup: {e}"
        logger.exception(error_msg)
        raise RuntimeError(error_msg) from e
    config = get_gateway_config()
    logger.info(f"Starting API Gateway on {config.host}:{config.port}")

    from deerflow.skills.projection import ensure_public_skill_projection

    public_projection_ready = await asyncio.to_thread(ensure_public_skill_projection, app_config=startup_config)
    if public_projection_ready:
        logger.info("Ensured the public skill projection; user projections repair lazily on sandbox acquire")

    # Agent observability (Monocle). Off by default; enabled with
    # MONOCLE_TRACING. Initialized here at startup — not at import time — so a
    # plain `import deerflow.agents` never installs a process-global tracer.
    # Unlike LangSmith/Langfuse, whose validation failures abort the agent run,
    # a bad Monocle config only logs: the Gateway keeps serving without tracing.
    try:
        setup_monocle_tracing_if_enabled()
    except Exception:  # observability must never break startup
        logger.exception("Monocle tracing setup failed; continuing without it")

    # Rebuild the derived memory retrieval index in the background. Scoped
    # searches remain correct while this runs because DeerMem lazily rebuilds
    # the requested scope when the full warm-up has not completed yet.
    retrieval_warm_task: asyncio.Task[None] | None = None
    try:
        from deerflow.agents.memory import get_memory_manager

        if startup_config.memory.enabled:
            manager = await asyncio.to_thread(get_memory_manager)
            warm_retrieval = getattr(manager, "warm_retrieval", None)
            if callable(warm_retrieval):
                retrieval_warm_task = asyncio.create_task(
                    _warm_memory_retrieval(manager),
                    name="memory-retrieval-warm-up",
                )
        else:
            logger.info("Memory is disabled; skipping retrieval index rebuild")
    except Exception as exc:
        logger.warning("Memory retrieval index rebuild skipped (%s)", type(exc).__name__)

    # Pre-warm tiktoken encoding cache so the first memory-injection request
    # never blocks on the BPE data download (which hits an OpenAI/Azure URL
    # that may be unreachable in restricted networks — see issue #3402).
    # Warm-up runs via the manager's `warm()` tier-3 hook. DeerMem.warm re-checks
    # token_counting=="char" and returns early, so char-mode backends never touch
    # tiktoken (avoids even the 5s probe in network-restricted deployments - see
    # issue #3429). A backend with nothing to warm (e.g. noop) returns None from
    # the base default -- log "skipping" instead of the misleading "warmed
    # successfully" so the log reflects what actually happened.
    try:
        from deerflow.agents.memory import get_memory_manager

        manager = await asyncio.to_thread(get_memory_manager)
        warmed = await asyncio.wait_for(
            asyncio.to_thread(manager.warm),
            timeout=5,
        )
        if warmed is None:
            logger.info("Memory backend %s has nothing to warm; skipping tiktoken warm-up", type(manager).__name__)
        elif warmed:
            logger.info("tiktoken encoding cache warmed successfully")
        else:
            logger.warning("tiktoken encoding cache warm-up failed; token counting will use character-based fallback until tiktoken loads successfully")
    except TimeoutError:
        logger.warning("tiktoken encoding cache warm-up timed out; token counting will use character-based fallback until tiktoken loads successfully")
    except Exception as exc:
        logger.warning("tiktoken warm-up skipped (%s)", type(exc).__name__)

    try:
        removed_upload_staging_files = await asyncio.to_thread(cleanup_stale_upload_staging_files)
        if removed_upload_staging_files:
            logger.info("Removed %d stale upload staging file(s)", removed_upload_staging_files)
    except Exception:
        logger.warning("Upload staging file cleanup skipped", exc_info=True)

    # Initialize LangGraph runtime components (StreamBridge, RunManager, checkpointer, store)
    from app.connections.chat_leaving import watch_leaving
    from app.connections.lifetime import connection_service_lifetime, watch_sign_in_service
    from app.gateway.chat_storage import chat_storage_lifecycle
    from app.gateway.gateway_observation import gateway_observation_lifetime
    from app.gateway.mcp_oauth_tokens import mcp_oauth_token_persistence
    from app.gateway.personal_mcp_access import personal_mcp_authority
    from app.gateway.pool_runtime import managed_pool_runtime
    from app.gateway.run_input_cleanup import begin_queued_upload_cleanup
    from app.gateway.storage_spaces import storage_spaces_lifecycle

    async with (
        gateway_observation_lifetime(enabled=startup_config.storage_spaces.enabled, started_at=entered_at),
        managed_pool_runtime(app, startup_config.storage_spaces),
        personal_mcp_authority(),
        connection_service_lifetime(app, startup_config) as connection_service,
        mcp_oauth_token_persistence(startup_config),
        storage_spaces_lifecycle(app),
        chat_storage_lifecycle(app, enabled=startup_config.storage_spaces.enabled),
        _runtime_with_mcp_pool_shutdown(app, startup_config) as drain_runs,
    ):
        logger.info("LangGraph runtime initialised")
        # The runtime bootstrap has applied pending migrations before the sweep.
        await asyncio.to_thread(connection_service.startup)
        watch_sign_in_service(connection_service)
        if getattr(app.state, "provider_keys_applied", False):
            # Keys set in the product were applied and the config reloaded
            # inside the runtime's start; what starts from here builds on it.
            startup_config = get_app_config()

        # Check admin bootstrap state and migrate orphan threads after admin exists.
        # Must run AFTER langgraph_runtime so app.state.store is available for thread migration
        await _ensure_admin_user(app)

        from app.gateway.storage_spaces import initialize_storage_spaces
        from deerflow.persistence.engine import get_session_factory

        await initialize_storage_spaces(app, startup_config.storage_spaces, session_factory=get_session_factory())

        from app.gateway.technical_screens import log_at_start

        await log_at_start(startup_config)

        # Phase-2 trash tier (§8.3): one retention sweep at startup, beside
        # the lazy trigger on the trash listing — no daemon, no scheduler.
        # Runs after langgraph_runtime so app.state.project_document_repo is
        # available. The per-user reconciliation walks every row and file, so
        # it is scheduled as a background task: gateway readiness never waits
        # on it, a failure is logged by the task itself, and shutdown gives the
        # in-flight sweep a bounded graceful budget before cancelling it; any
        # already-started file worker drains before the runtime is torn down.
        app.state.startup_trash_sweep_task = None if startup_config.storage_spaces.enabled else asyncio.create_task(_run_startup_trash_sweep(app, startup_config))

        from app.gateway.left_sessions import keep_ending

        app.state.left_sessions_task = asyncio.create_task(keep_ending(get_session_factory())) if get_session_factory() is not None else None

        refuse_summaries_on_storage_spaces(startup_config)

        # Best-effort per-document summary generation.
        # Workers start only when projects.summaries_enabled is true; the
        # write routes' enqueue is a no-op otherwise. Needs the session
        # factory and paths, both ready after langgraph_runtime.
        try:
            from deerflow.config.paths import get_paths
            from deerflow.persistence.engine import get_session_factory
            from deerflow.projects.summaries import init_summary_generator

            _summary_sf = get_session_factory()
            if _summary_sf is not None:
                summary_generator = init_summary_generator(session_factory=_summary_sf, paths=get_paths(), app_config=startup_config)
                await summary_generator.start()
                app.state.summary_generator = summary_generator
        except Exception:
            logger.exception("Failed to start summary generation workers")

        # At-rest credentials cipher (DEER_FLOW_CREDENTIALS_KEY) shared by every
        # ChannelConnectionRepository this process builds; None when no enabled
        # feature stores credentials.
        credentials_cipher = await _load_credentials_cipher(startup_config)
        app.state.credentials_cipher = credentials_cipher
        # The tokens it leaves with are opened with this key.
        watch_leaving(connection_service, lambda: channel_connections._get_runtime_config_store(Request({"type": "http", "app": app})))

        # Enqueue side of the scheduled-run notification outbox (issue #4254).
        # It only needs the durable table, so it is wired with the scheduler;
        # the delivery worker starts after the channel service, further down.
        notification_connection_repo = scheduled_notification_repo = None
        try:
            notification_connection_repo, scheduled_notification_repo = _scheduled_task_notification_repos(startup_config, credentials_cipher)
        except Exception:
            logger.exception("Failed to prepare the scheduled-task notification outbox")

        try:
            from app.gateway.services import launch_scheduled_thread_run
            from app.scheduler import ScheduledTaskService
            from app.scheduler.run_time_bound import get_owned_worker_task
            from deerflow.agent_instances import timed_tasks

            async def _stop_scheduled_run(run_id: str) -> object:
                # The run manager is resolved when a run is stopped, not when
                # the scheduler is built, like the other closures over `app`.
                return await app.state.run_manager.cancel(run_id, action="interrupt")

            async def _scheduled_run_task(run_id: str) -> asyncio.Task | None:
                # A run's sandbox is held until its worker task has finished,
                # which is later than its status reading ``interrupted``.
                return await get_owned_worker_task(app.state.run_manager, run_id)

            if getattr(app.state, "scheduled_task_repo", None) is not None and getattr(app.state, "scheduled_task_run_repo", None) is not None:
                web_notice_observer = time_observer = None
                if "telegram_bots" in (getattr(startup_config, "model_extra", None) or {}):
                    from app.telegram_bots.config import load_config as load_telegram_config
                    from app.telegram_bots.scheduled_notices import scheduled_notice_observer
                    from app.telegram_bots.task_time_notices import task_time_observer
                    from deerflow.persistence.engine import get_session_factory

                    telegram_config = load_telegram_config(startup_config)
                    web_notice_observer = scheduled_notice_observer(get_session_factory(), telegram_config)
                    time_observer = task_time_observer(get_session_factory(), telegram_config)
                workers = []
                if timed_tasks.SYNTH_TASKS_READY:
                    # Not while closed: every poll asks each worker, so one more would mean more queries.
                    from app.gateway.synth_worker import SynthWorker

                    workers.append(SynthWorker(app, limit_seconds=startup_config.scheduler.synth_max_run_seconds))
                scheduled_task_service = ScheduledTaskService(
                    workers=workers,
                    max_run_seconds=startup_config.scheduler.max_run_seconds,
                    stop_run=_stop_scheduled_run,
                    get_run_task=_scheduled_run_task,
                    task_repo=app.state.scheduled_task_repo,
                    task_run_repo=app.state.scheduled_task_run_repo,
                    event_store=getattr(app.state, "run_event_store", None),
                    launch_run=lambda **kwargs: launch_scheduled_thread_run(app=app, **kwargs),
                    poll_interval_seconds=startup_config.scheduler.poll_interval_seconds,
                    lease_seconds=startup_config.scheduler.lease_seconds,
                    max_concurrent_runs=startup_config.scheduler.max_concurrent_runs,
                    max_concurrent_runs_per_user=startup_config.scheduler.max_concurrent_runs_per_user,
                    queue_timeout_seconds=startup_config.scheduler.queue_timeout_seconds,
                    multi_instance=startup_config.scheduler.multi_instance,
                    run_lease_grace_seconds=startup_config.run_ownership.grace_seconds,
                    connection_repo=notification_connection_repo,
                    notification_repo=scheduled_notification_repo,
                    web_notice_observer=web_notice_observer,
                    time_observer=time_observer,
                )
                app.state.scheduled_task_service = scheduled_task_service
                if startup_config.scheduler.enabled:
                    await scheduled_task_service.start()
        except Exception:
            logger.exception("Failed to initialize scheduled task service")
            # If an enabled scheduler rejects start(), keep that rejection as a
            # lifespan failure instead of exposing a half-started service.
            if startup_config.scheduler.enabled:
                raise

        # Scheduler recovery must succeed before channels acquire tasks. Their
        # cleanup scope also covers every later startup failure and cancellation.
        async with _channel_services_lifetime(app, startup_config, credentials_cipher=credentials_cipher):
            # Delivery side of the scheduled-run notification outbox (issue #4254).
            # It starts here rather than next to the scheduler: the scheduler starts
            # before the channel service, and delivery needs that service running.
            # It is stopped before the channels by _shutdown_channel_services.
            try:
                await _start_scheduled_task_notification_delivery(app, startup_config, scheduled_notification_repo, notification_connection_repo)
            except Exception:
                logger.exception("Failed to start scheduled-task IM notification delivery")

            from app.gateway.services import launch_mcp_task_notification_run
            from app.mcp_tasks import McpTaskService
            from deerflow.config.extensions_config import ExtensionsConfig
            from deerflow.config.mcp_tasks_config import McpTasksConfig
            from deerflow.mcp.task_tool_caller import McpTaskToolCaller
            from deerflow.mcp.tasks import (
                ORDINARY_MCP_TASK_DRIVER,
                McpTaskDriverRegistry,
                OrdinaryMcpTaskDriver,
            )
            from deerflow.mcp.tasks.runtime import (
                set_mcp_task_config_snapshot,
                set_mcp_task_submitter,
                validate_mcp_task_runtime_configuration,
            )

            task_extensions_config = ExtensionsConfig.from_file()
            mcp_tasks_config = getattr(startup_config, "mcp_tasks", McpTasksConfig())
            mcp_task_repo = getattr(app.state, "mcp_task_repo", None)
            app.state.mcp_tasks_available = False
            set_mcp_task_submitter(None)
            set_mcp_task_config_snapshot(task_extensions_config)
            validate_mcp_task_runtime_configuration(
                mcp_tasks_config=mcp_tasks_config,
                extensions_config=task_extensions_config,
                repository_available=mcp_task_repo is not None,
            )
            if mcp_task_repo is not None:
                mcp_task_drivers = McpTaskDriverRegistry()
                mcp_task_drivers.register(
                    ORDINARY_MCP_TASK_DRIVER,
                    OrdinaryMcpTaskDriver(McpTaskToolCaller(task_extensions_config)),
                )
                mcp_task_service = McpTaskService(
                    repository=mcp_task_repo,
                    drivers=mcp_task_drivers,
                    poll_interval_seconds=mcp_tasks_config.poll_interval_seconds,
                    lease_seconds=mcp_tasks_config.lease_seconds,
                    max_concurrent_polls=mcp_tasks_config.max_concurrent_polls,
                    max_poll_backoff_seconds=mcp_tasks_config.max_poll_backoff_seconds,
                    input_required_poll_interval_seconds=mcp_tasks_config.input_required_poll_interval_seconds,
                    tracking_degraded_after_errors=mcp_tasks_config.tracking_degraded_after_errors,
                    max_result_bytes=mcp_tasks_config.max_result_bytes,
                    result_preview_max_chars=mcp_tasks_config.result_preview_max_chars,
                    launch_notification=lambda **kwargs: launch_mcp_task_notification_run(app=app, **kwargs),
                    include_notification_source=True,
                    get_run=lambda run_id, **kwargs: app.state.run_manager.get(
                        run_id,
                        raise_on_store_error=True,
                        **kwargs,
                    ),
                )
                app.state.mcp_task_drivers = mcp_task_drivers
                app.state.mcp_task_service = mcp_task_service
                if mcp_tasks_config.enabled:
                    await mcp_task_service.start()
                    set_mcp_task_submitter(mcp_task_service)
                    app.state.mcp_tasks_available = True

            from app.subagent_batches import SubagentBatchService
            from app.subagent_batches.service import batch_owner_allowed
            from deerflow.subagents.batch_runtime import set_subagent_batch_submitter

            batch_repo = getattr(app.state, "subagent_batch_repo", None)
            app.state.subagent_batches_available = False
            set_subagent_batch_submitter(None)
            if subagent_batches_config.enabled and batch_repo is None:
                raise RuntimeError("subagent_batches.enabled requires database.backend sqlite or postgres")
            if batch_repo is not None:
                from app.subagent_batches.continuation import BatchContinuations
                from app.subagent_batches.identity import resolve_batch_principal
                from app.subagent_batches.recovery import recover_unavailable_batches

                await recover_unavailable_batches(batch_repo, agent_enabled=subagent_batches_config.enabled)
                continuations = BatchContinuations(app, agent_enabled=subagent_batches_config.enabled, agent_max_items=subagent_batches_config.agent_max_items, agent_work_seconds=subagent_batches_config.agent_max_work_seconds)
                app.state.batch_continuations = continuations
                batch_service = SubagentBatchService(
                    repository=batch_repo,
                    config=subagent_batches_config,
                    runtime_config=subagent_runtime_config,
                    extensions=getattr(app.state, "extensions", None),
                    owner_access=batch_owner_allowed,
                    classify_submission=continuations.admit_submission,
                    claim_agent_jobs=continuations.claim_agent_jobs if subagent_batches_config.enabled else None,
                    prepare_continuation=continuations.prepare,
                    dispatch_continuation=continuations.dispatch,
                    cancel_continuation=continuations.cancel,
                    resolve_principal=lambda batch: resolve_batch_principal(batch, load_user=app.state.agent_runs_host.load_user),
                )
                app.state.subagent_batch_service = batch_service
                if subagent_batches_config.enabled:
                    await batch_service.start()
                    set_subagent_batch_submitter(batch_service)
                    app.state.subagent_batches_available = True

            from app.gateway.account_export import AccountExportService, remove_left_exports, runs_in_this_process
            from deerflow.config.paths import get_paths

            app.state.account_export = None
            if runs_in_this_process(multi_gateway=False):
                # Also empties what an earlier Gateway left prepared: nothing outlives its download.
                app.state.account_export = AccountExportService(
                    app,
                    paths=get_paths(),
                    config=lambda: get_app_config().account_export,
                    spill_dir_name=lambda: getattr(getattr(get_app_config(), "tool_output", None), "storage_subdir", None),
                )
            else:
                # No export is prepared here, but one an earlier single-process run left still goes.
                remove_left_exports(get_paths())

            from app.gateway.account_ends import account_work_of

            app.state.account_work = account_work_of(app)
            if app.state.account_work is not None:
                await app.state.account_work.start()

            from app.gateway.answer_starts import go_on_after_a_restart
            from app.gateway.routers import company_model_keys

            upload_cleanup = begin_queued_upload_cleanup(app)
            missed_answers = asyncio.create_task(go_on_after_a_restart(app))
            try:
                try:
                    yield
                finally:
                    # All in one call, as its time limit is part of the stop grace period. What a
                    # company key's tests have not saved by now is not saved.
                    await end_tasks([upload_cleanup, missed_answers, app.state.left_sessions_task, *company_model_keys.running(), *connection_service.tasks])
                    connection_service.tasks.clear()
            finally:
                # Next: it reaches the stores and services that stop after it.
                if app.state.account_work is not None:
                    await app.state.account_work.stop()
                if app.state.account_export is not None:
                    await app.state.account_export.close()

            await _shutdown_startup_trash_sweep(app)
            try:
                from deerflow.projects.summaries import get_summary_generator, reset_summary_generator

                _generator = get_summary_generator()
                if _generator is not None:
                    await _generator.stop()
                reset_summary_generator()
            except Exception:
                logger.exception("Failed to stop summary generation workers")

        await _shutdown_scheduled_task_service(app)

        if getattr(app.state, "mcp_task_service", None) is not None:
            app.state.mcp_tasks_available = False
            try:
                await app.state.mcp_task_service.stop()
            except Exception:
                logger.exception("Failed to stop MCP task service")
            finally:
                from deerflow.mcp.tasks.runtime import set_mcp_task_submitter

                set_mcp_task_submitter(None)
        from deerflow.mcp.tasks.runtime import set_mcp_task_config_snapshot

        set_mcp_task_config_snapshot(None)

        await _shutdown_subagent_batch_service(app)

        # Browser sessions have their own bounded teardown. MCP sessions close
        # after the runtime drains runs, since those runs may still call tools.
        try:
            from deerflow.community.browser_automation import get_browser_session_manager

            closed = await asyncio.wait_for(
                get_browser_session_manager().close_all_sessions(),
                timeout=_SHUTDOWN_HOOK_TIMEOUT_SECONDS,
            )
            if closed:
                logger.info("Closed %d browser session(s)", closed)
        except TimeoutError:
            logger.warning(
                "Browser session shutdown exceeded %.1fs; proceeding with worker exit.",
                _SHUTDOWN_HOOK_TIMEOUT_SECONDS,
            )
        except Exception:
            logger.exception("Failed to close browser sessions")

        # Drain the runs, then the memory backend's pending-update buffer,
        # before the worker exits (best-effort, bounded). What starts runs is
        # already stopped above, and a run that is finishing still queues its
        # memory update. The flush never waits for them longer than their own
        # grace. ``shutdown_flush`` also saves what is added while it waits,
        # within the same budget; an update a slower run makes later is
        # best-effort, and instance memory refuses it.
        #
        # No host-level pending/processing guard: ``shutdown_flush``
        # short-circuits on a truly idle buffer (returns True immediately), so
        # calling it unconditionally is cheap and keeps the in-flight-worker
        # race entirely inside the backend (where the buffer lives) -- the host
        # cannot "forget" that case the way a ``pending_count > 0``-only guard
        # would (review #6 on the original PR).
        #
        # K8s caveat: ``shutdown_flush_timeout_seconds`` must fit inside the
        # pod's ``terminationGracePeriodSeconds`` (channel stop + browser
        # session close + the brief retrieval-warm wait + run drain +
        # config/backend resolution + this flush + backend close + buffer),
        # set on the gateway Helm deployment -- or K8s SIGKILLs the drain
        # mid-flight and the loss this is fixing is silently re-introduced.
        # Backend close has no host timeout: overrides must be quick or
        # internally bounded, since cancellation waits for that worker too.
        # The retrieval index is derived from canonical memory files, so its
        # wait is independently capped and never consumes the flush budget.
        retrieval_warm_finished = True
        if retrieval_warm_task is not None and not retrieval_warm_task.done():
            try:
                await asyncio.wait_for(
                    asyncio.shield(retrieval_warm_task),
                    timeout=min(
                        _RETRIEVAL_WARM_SHUTDOWN_TIMEOUT_SECONDS,
                        startup_config.memory.shutdown_flush_timeout_seconds,
                    ),
                )
            except TimeoutError:
                retrieval_warm_finished = False
                logger.warning("Memory retrieval index rebuild is still running; leaving its connection open during shutdown")

        # ``asyncio.to_thread`` cancellation only detaches the awaiter; the
        # worker keeps running. Treat drain + resolve + flush + close as one
        # owned shutdown operation so lifespan cancellation cannot skip the
        # flush, close the backend underneath it or return while a worker is live.
        await await_drained(_shutdown_runs_and_memory(app, drain_runs=drain_runs, retrieval_warm_finished=retrieval_warm_finished))

    logger.info("Shutting down API Gateway")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application.

    Returns:
        Configured FastAPI application instance.
    """
    config = get_gateway_config()
    docs_url = "/docs" if config.enable_docs else None
    redoc_url = "/redoc" if config.enable_docs else None
    openapi_url = "/openapi.json" if config.enable_docs else None

    app = FastAPI(
        title="DeerFlow API Gateway",
        description="""
## DeerFlow API Gateway

API Gateway for DeerFlow - A LangGraph-based AI agent backend with sandbox execution capabilities.

### Features

- **Models Management**: Query and retrieve available AI models
- **MCP Configuration**: Manage Model Context Protocol (MCP) server configurations
- **Memory Management**: Access and manage global memory data for personalized conversations
- **Skills Management**: Query and manage skills and their enabled status
- **Artifacts**: Access thread artifacts and generated files
- **Health Monitoring**: System health check endpoints

### Architecture

LangGraph-compatible requests are routed through nginx to this gateway.
This gateway provides runtime endpoints for agent runs plus custom endpoints for models, MCP configuration, skills, and artifacts.
        """,
        version="0.1.0",
        lifespan=lifespan,
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        openapi_tags=[
            {
                "name": "models",
                "description": "Operations for querying available AI models and their configurations",
            },
            {
                "name": "mcp",
                "description": "Manage Model Context Protocol (MCP) server configurations",
            },
            {
                "name": "memory",
                "description": "Access and manage global memory data for personalized conversations",
            },
            {
                "name": "skills",
                "description": "Manage skills and their configurations",
            },
            {
                "name": "artifacts",
                "description": "Access and download thread artifacts and generated files",
            },
            {
                "name": "uploads",
                "description": "Upload and manage user files for threads",
            },
            {
                "name": "threads",
                "description": "Manage DeerFlow thread-local filesystem data",
            },
            {
                "name": "agents",
                "description": "Create and manage custom agents with per-agent config and prompts",
            },
            {
                "name": "suggestions",
                "description": "Generate follow-up question suggestions for conversations",
            },
            {
                "name": "input-polish",
                "description": "Polish composer draft input before sending",
            },
            {
                "name": "channels",
                "description": "Manage IM channel integrations (Feishu, Slack, Telegram)",
            },
            {
                "name": "assistants-compat",
                "description": "LangGraph Platform-compatible assistants API (stub)",
            },
            {
                "name": "runs",
                "description": "LangGraph Platform-compatible runs lifecycle (create, stream, cancel)",
            },
            {
                "name": "health",
                "description": "Health check and system status endpoints",
            },
        ],
    )

    # Auth: reject unauthenticated requests to non-public paths (fail-closed safety net)
    from sqlalchemy.exc import DBAPIError

    from app.gateway.cut_waits import AnswersCutWaits
    from app.gateway.refusals import SynthUnavailable, off_handler, refusal_handler, unavailable_handler
    from app.gateway.storable_text import NamesNothing, invalid_handler, unstorable_handler
    from deerflow.agent_instances.contract import Refusal
    from deerflow.persistence.user.access import AccountIsOff

    app.add_exception_handler(Refusal, refusal_handler)
    app.add_exception_handler(SynthUnavailable, unavailable_handler)
    app.add_exception_handler(AccountIsOff, off_handler)
    app.add_exception_handler(DBAPIError, unstorable_handler)
    app.add_exception_handler(RequestValidationError, invalid_handler)

    @app.middleware("http")
    async def bind_customer_policy(request: Request, call_next):
        from app.gateway.customer_administration import request_customer_administration_policy, resolve_customer_management_actor
        from deerflow.runtime.customer_administration import bind_customer_administration_policy, bind_customer_management_actor, bind_customer_management_actor_role, customer_management_actor_role

        actor = await resolve_customer_management_actor(request)
        role = customer_management_actor_role(actor)
        with bind_customer_administration_policy(request_customer_administration_policy(request)), bind_customer_management_actor(actor), bind_customer_management_actor_role(role):
            return await call_next(request)

    app.add_middleware(AuthMiddleware)

    # Give contributed routers a neutral way to ask "is this caller an admin"
    # without importing app.gateway.deps, which would pin them to an
    # unpublished internal layer and defeat independent distribution. The
    # resolver mirrors require_admin_user's primary path (deps.py): it reads
    # request.state.user, which AuthMiddleware stamps before any router runs,
    # rather than the async get_current_user_from_request/get_optional_user_from_request
    # accessors that exist for tests and alternative ASGI compositions. Staying
    # synchronous keeps resolve_principal/require_admin usable from both sync
    # and async route handlers.
    def _resolve_extension_principal(request):
        """Project the host's auth context into the neutral extension shape.

        Deliberately a projection, not a handle: an extension gets the
        questions it may ask (who, is that an admin, and what role they
        hold), not the host's AuthContext, which would pin every extension to
        its internals.
        """
        user = getattr(request.state, "user", None)
        if user is None:
            return None
        system_role = getattr(user, "system_role", None)
        # PAT credentials never carry admin capability (#5041): suppress every
        # admin signal — both ``is_admin`` and the ``admin`` role — so an
        # admin-owned PAT cannot regain admin through extension-side
        # require_admin, mirroring deps.is_admin_user's PAT guard.
        auth_source = getattr(request.state, "auth_source", None)
        is_pat = auth_source == AUTH_SOURCE_PAT
        is_admin = system_role == "admin" and not is_pat
        roles = () if is_pat and system_role == "admin" else (system_role,) if isinstance(system_role, str) and system_role else ()
        return ExtensionPrincipal(
            user_id=str(user.id),
            is_admin=is_admin,
            is_internal=auth_source == AUTH_SOURCE_INTERNAL,
            # The host's only role concept is the single system_role column
            # (e.g. "admin", "user") — there is no multi-role system to
            # project, so a set role becomes the one-element tuple rather
            # than reading a "roles" attribute the user model never had.
            roles=roles,
        )

    setattr(app.state, EXTENSION_PRINCIPAL_RESOLVER_KEY, _resolve_extension_principal)

    # Contributed management routes ask the same provider the tool path uses,
    # through a neutral ``bool | None`` answer. The host owns plugin-namespace
    # validation and the request-scoped provider; the handler only asks.
    setattr(app.state, EXTENSION_PLUGIN_AUTHZ_RESOLVER_KEY, _resolve_extension_plugin_management)
    setattr(app.state, EXTENSION_PLUGIN_AUTHZ_RESOLVER_ASYNC_KEY, _resolve_extension_plugin_management_async)

    def _resolve_extension_run_evidence_reader(request):
        """Bind evidence access to the principal stamped by AuthMiddleware."""
        principal = _resolve_extension_principal(request)
        auth = getattr(request.state, "auth", None)
        if principal is None or not principal.user_id or auth is None or not auth.has_permission("runs", "read"):
            raise PermissionError("run evidence requires an authenticated user with runs:read")
        factory = getattr(app.state, "run_evidence_reader_factory", None)
        if factory is None:
            return None
        return factory.for_principal(principal)

    setattr(app.state, RUN_EVIDENCE_READER_RESOLVER_KEY, _resolve_extension_run_evidence_reader)

    from deerflow_extension_api.agent_runs import AGENT_RUNS_RESOLVER_KEY

    def _resolve_extension_agent_runs(request):
        host = getattr(app.state, "agent_runs_host", None)
        return host.bind(request) if host is not None else None

    setattr(app.state, AGENT_RUNS_RESOLVER_KEY, _resolve_extension_agent_runs)

    # CSRF: Double Submit Cookie pattern for state-changing requests
    app.add_middleware(CSRFMiddleware)
    from app.gateway.routers import ai_models, chat_model_choice, company_model_keys, model_states, where_text_goes

    app.add_middleware(company_model_keys.PrivateResponses)
    # Outside of everything that asks a database, so strangers get its answer too.
    app.add_middleware(NamesNothing)
    app.add_middleware(AnswersCutWaits)
    app.include_router(company_model_keys.router)
    app.include_router(model_states.router)
    app.include_router(ai_models.router)
    app.include_router(where_text_goes.router)
    app.include_router(chat_model_choice.router)

    # CORS: the unified nginx endpoint is same-origin by default. Split-origin
    # browser clients must opt in with this explicit Gateway allowlist so CORS
    # and CSRF origin checks share the same source of truth. They also need the
    # run id the Gateway returns in a non-safelisted response header; without
    # exposing it the SDK never reports a created run, so a new thread keeps its
    # placeholder route and every action gated on an established thread stays
    # hidden until the page is reloaded.
    cors_origins = sorted(get_configured_cors_origins())
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=list(CORS_EXPOSED_HEADERS),
        )

    # The Gateway's own HTML pages (the API documentation) do not pass through
    # the web app, so they say here who may frame them.
    app.add_middleware(PageFramingMiddleware)

    # Request trace correlation: bind one trace id per Gateway HTTP request
    # and write it to the response start headers. Ungated, so it works without
    # a config.yaml and needs no restart; logging.enhance.enabled only decides
    # whether that id is printed into log records.
    app.add_middleware(TraceMiddleware)

    # Python extensions load once while the Gateway app is constructed. Agent
    # middleware builders consume the same immutable set through the process
    # singleton; app.state exposes it to the Gateway runtime.
    from deerflow.extensions import (
        EMPTY_EXTENSIONS,
        ExtensionLoadError,
        initialize_runtime_diagnostics,
        load_extensions,
        record_runtime_diagnostics,
        set_loaded_extensions,
    )

    # Resolving the configured plugin list is deliberately outside the
    # fail-open guard below: a config.yaml that exists but cannot be parsed or
    # validated is a configuration failure, not an extension failure. Reporting
    # it as the latter would silently drop a `required: true` extension instead
    # of failing the boot. Only an absent config.yaml is tolerated — create_app()
    # runs at import time, and lifespan still performs strict config loading
    # before serving.
    try:
        configured_app_config = get_app_config()
        from deerflow.runtime.customer_administration import capture_customer_administration_policy

        app.state.customer_administration_policy = capture_customer_administration_policy(configured_app_config)
        configured_plugins = configured_app_config.plugins
        if getattr(getattr(configured_app_config, "storage_spaces", None), "enabled", False) is True:
            from deerflow.features.plugins import with_default_features

            configured_plugins = with_default_features(configured_plugins)
    except FileNotFoundError:
        logger.debug("config.yaml not found while constructing Gateway app; loading no extensions for this app instance")
        configured_plugins = []
        app.state.customer_administration_policy = None

    try:
        loaded_extensions, extension_diagnostics = load_extensions(configured_plugins)
    except ExtensionLoadError:
        # `required: true` makes the extension part of the startup contract.
        # Booting without it would silently change configured behaviour.
        raise
    except Exception:
        logger.exception("Extension loading failed; continuing with no extensions")
        loaded_extensions, extension_diagnostics = EMPTY_EXTENSIONS, []
    set_loaded_extensions(loaded_extensions)
    app.state.extensions = loaded_extensions
    app.state.extension_diagnostics = initialize_runtime_diagnostics(extension_diagnostics)

    # Include routers
    # Models API is mounted at /api/models
    from app.gateway.routers import managed_models

    app.include_router(managed_models.router)
    app.include_router(models.router)

    # Model provider catalogue, and cleanup of leftover keys, at /api/provider-keys
    app.include_router(provider_keys.router)

    # Features API is mounted at /api/features
    app.include_router(features.router)

    # A person's download of all their own data at /api/account/export
    app.include_router(account_export.router)

    # Branding API (the tenant bundle's logo) is mounted at /api/branding
    app.include_router(branding.router)

    # The product's name, public for the sign-in page, at /api/v1/auth/product
    app.include_router(product.router)

    # One conversation's transcript at /api/threads/{thread_id}/export
    app.include_router(thread_export.router)

    # A conversation's sandbox built ahead of its first turn at /api/threads/{thread_id}/workspace/prewarm
    app.include_router(thread_workspace.router)

    # A connected service's question, for the person asked, at /api/threads/{thread_id}/service-questions/{request_id}
    app.include_router(service_questions.router)

    # One run's delivery verdict at /api/threads/{thread_id}/runs/{run_id}/delivery
    app.include_router(run_delivery.router)

    # Console API (cross-thread observability) is mounted at /api/console
    app.include_router(console.router)

    # Upstream's admin_users router is deliberately not mounted (decision c):
    # an administrator turns accounts off and on at /api/v1/people.

    # MCP API is mounted at /api/mcp
    app.include_router(capabilities.router)
    app.include_router(mcp.router)
    app.include_router(personal_mcp.router)
    from app.connections import sign_in_routes
    from app.connections.access_log import install_callback_log_filter
    from app.gateway.routers import themes

    install_callback_log_filter()
    app.include_router(connections.router)
    app.include_router(sign_in_routes.router, prefix="/api/connections", tags=["connections"])
    app.include_router(themes.router)

    # Durable MCP tasks are scoped to their owning thread.
    app.include_router(mcp_tasks.router)
    app.include_router(subagent_batches.router)

    # Memory API is mounted at /api/memory
    app.include_router(memory.router)

    # Skills API is mounted at /api/skills
    app.include_router(skills.router)
    app.include_router(skill_mutations.router)

    # First-party integrations API is mounted at /api/integrations
    app.include_router(integrations.router)

    # Read-only RAGFlow catalog for chat knowledge-scope selection.
    app.include_router(knowledge.router)

    # Artifacts API is mounted at /api/threads/{thread_id}/artifacts
    app.include_router(artifacts.router)

    # Browser API is mounted at /api/threads/{thread_id}/browser
    app.include_router(browser.router)

    # Uploads API is mounted at /api/threads/{thread_id}/uploads
    app.include_router(uploads.router)
    app.include_router(conversation_files.router)
    app.include_router(continued_conversations.router)

    # The person's own files: /api/files, plus /api/threads/{thread_id}/files to keep one
    app.include_router(file_browser.router)
    app.include_router(files.router)
    app.include_router(spaces.router)

    # The company's Shared area at /api/shared
    from app.gateway.routers import shared_conversations

    app.include_router(shared.router)
    app.include_router(shared_conversations.router)

    # Thread cleanup API is mounted at /api/threads/{thread_id}
    app.include_router(search.router)
    app.include_router(threads.router)

    # Per-user activity feed (own prefix, so /api/threads/{thread_id} never captures it)
    app.include_router(thread_activity.router)

    # Scheduled tasks API is mounted at /api/scheduled-tasks
    app.include_router(scheduled_tasks.router)

    # Whether a scheduler is running here at /api/scheduler
    app.include_router(scheduler_state.router)

    # Agents API is mounted at /api/agents
    app.include_router(agents.router)
    app.include_router(agent_instances.router)
    app.include_router(own_words.router)
    app.include_router(agent_home.router)
    app.include_router(synth_files.router)
    app.include_router(agent_work.router)
    app.include_router(synth_tasks.router)
    app.include_router(synth_tasks.lists)
    app.include_router(human_input.router)
    # Projects API is mounted at /api/projects
    app.include_router(projects.router)
    # Project document shelf API is mounted at /api/projects/{id}/documents
    app.include_router(project_documents.router)
    # Project conversation-files view is mounted at /api/projects/{id}/thread-files
    app.include_router(project_thread_files.router)
    # Trash API is mounted at /api/trash
    app.include_router(trash.router)

    # Deployment-level subagent catalog and admin management.
    app.include_router(subagents.router)

    # Suggestions API is mounted at /api/threads/{thread_id}/suggestions
    app.include_router(suggestions.router)

    # Input polishing API is mounted at /api/input-polish
    app.include_router(input_polish.router)
    app.include_router(voice_input.router)

    # User-facing IM channel connection API is mounted at /api/channels
    app.include_router(channel_connections.router)
    app.include_router(slack_app.router)

    # Channels API is mounted at /api/channels
    app.include_router(channels.router)

    # Assistants compatibility API (LangGraph Platform stub)
    app.include_router(assistants_compat.router)

    app.include_router(plugins.router)

    # Auth API is mounted at /api/v1/auth
    # Before the route of the same address that it takes the place of once the page "People" is there.
    app.include_router(people.adding)
    app.include_router(auth.router)
    app.include_router(people.router)
    app.include_router(people.own)
    app.include_router(password_links.router)
    app.include_router(password_links.my_links)
    app.include_router(user_preferences.router)
    if first_page.FIRST_PAGE_READY:
        app.include_router(first_page_routes.router)
    app.include_router(telegram_bots_router)
    app.include_router(im_notification_preferences.router)

    # Feedback API is mounted at /api/threads/{thread_id}/runs/{run_id}/feedback
    app.include_router(feedback.router)

    # Thread Runs API (LangGraph Platform-compatible runs lifecycle)
    app.include_router(thread_runs.router)
    app.include_router(run_output.router, prefix="/api/threads")

    # Stateless Runs API (stream/wait without a pre-existing thread)
    app.include_router(runs.router)

    # GitHub webhooks API is mounted at /api/webhooks/github
    # Exempt from auth and CSRF middleware (see auth_middleware._PUBLIC_PATH_PREFIXES
    # and csrf_middleware.should_check_csrf); authenticity is enforced via the
    # X-Hub-Signature-256 HMAC against GITHUB_WEBHOOK_SECRET.
    # Including this router transitively imports app.gateway.github, which
    # registers the GitHub channel's ChannelRunPolicy as an import side-effect.
    #
    # Fail-closed: only mount the route when a webhook secret is configured
    # (or when the explicit DEER_FLOW_ALLOW_UNVERIFIED_GITHUB_WEBHOOKS=1
    # dev opt-in is set). A misconfigured deployment without a secret cannot
    # serve forged deliveries because the URL responds 404 — there is no
    # handler to reach.
    if github_webhooks.is_route_enabled():
        app.include_router(github_webhooks.router)
        logger.info("GitHub webhooks route mounted at /api/webhooks/github")
    else:
        logger.warning("GitHub webhooks route NOT mounted: GITHUB_WEBHOOK_SECRET unset and DEER_FLOW_ALLOW_UNVERIFIED_GITHUB_WEBHOOKS not set. /api/webhooks/github will respond 404. Configure either env var to enable the route.")

    @app.get("/health", tags=["health"])
    async def health_check() -> dict[str, str]:
        """Health check endpoint.

        Returns:
            Service health status information.
        """
        from app.gateway.auth.mode import auth_mode, registration_state
        from app.gateway.storage_spaces import storage_health

        return {
            "status": "healthy",
            "service": "deer-flow-gateway",
            # Which way people sign in, for an apply to assert before it
            # publishes the tenant: "local" or "sign_on_only", read live like
            # every door reads it -- and whether a visitor may create their
            # own account there, "open" or "closed" (always closed in
            # sign-on-only mode).
            "auth_mode": auth_mode(),
            "registration": registration_state(),
            **await storage_health(app),
        }

    @app.get("/health/ready", tags=["health"])
    async def readiness_check(request: Request, response: Response) -> dict[str, str]:
        """Readiness endpoint: 200 when the backends behind agent runs are reachable.

        Probes the ORM engine behind ``database:``, the effective LangGraph
        checkpointer/Store backend (legacy ``checkpointer:`` section, otherwise
        derived from ``database:``), the stream bridge's Redis backend and the
        required streaming/login Redis clients concurrently beneath one bounded
        deadline, and reports the sandbox provisioner's own ``/health`` without
        gating on it. Targets come from the startup snapshot recorded by
        ``langgraph_runtime`` (never hot-reloaded config), so orchestrators can
        gate on the gateway actually being ready rather than merely alive.
        Required Redis is checked through the lifecycle-owned probe (one-second
        result cache). Returns 503 with ``status: degraded`` when a gating probe
        fails or a startup target cannot be resolved; the provisioner verdict is
        informational because every replica shares one provisioner.
        """
        state = request.app.state
        status_code, payload = await readiness_payload(
            getattr(state, READINESS_CHECKPOINTER_CONFIG_ATTR, None),
            getattr(state, "redis_readiness", None),
            stream_bridge=getattr(state, "stream_bridge", None),
            provisioner_url=getattr(state, READINESS_PROVISIONER_URL_ATTR, None),
        )
        response.status_code = status_code
        return payload

    # Extension routes are deliberately last: FastAPI/Starlette dispatches in
    # registration order, so every host route (including conditional routes
    # and /health) keeps precedence. Definite shadows are rejected with an
    # attributed diagnostic while unrelated extension routers still mount.
    from deerflow.extensions.gateway import include_contributed_routers

    record_runtime_diagnostics(include_contributed_routers(app, loaded_extensions))

    return app


# Create app instance for uvicorn
app = create_app()
app.state.freeze_start_objects = True
