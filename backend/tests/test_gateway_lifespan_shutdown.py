"""Regression tests for Gateway lifespan shutdown.

These tests guard the invariant that lifespan shutdown is *bounded*: a
misbehaving channel whose ``stop()`` blocks forever must not keep the
uvicorn worker alive. A hung worker is the precondition for the
signal-reentrancy deadlock described in
``app.gateway.app._SHUTDOWN_HOOK_TIMEOUT_SECONDS``.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import threading
from contextlib import ExitStack, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from test_batch_dependencies import create as create_batch
from test_batch_dependencies import repo as _batch_repo_fixture

from deerflow.config.storage_spaces_config import StorageSpacesConfig
from deerflow.config.tenant_bundle import TenantBundleConfig
from deerflow.config.ui_config import UiConfig

batch_repository = _batch_repo_fixture


@asynccontextmanager
async def _noop_langgraph_runtime(_app, _startup_config):
    yield


@asynccontextmanager
async def _langgraph_runtime_with_scheduler_repositories(app, _startup_config):
    app.state.scheduled_task_repo = object()
    app.state.scheduled_task_run_repo = object()
    yield


def test_enabled_scheduler_start_failure_aborts_gateway_lifespan():
    """An enabled scheduler must fail lifespan before channel or request admission."""
    from app.gateway.app import lifespan

    async def scenario():
        app = FastAPI()
        startup_config = MagicMock()
        startup_config.tenant_bundle = TenantBundleConfig()
        startup_config.ui = UiConfig()
        startup_config.storage_spaces = StorageSpacesConfig()
        startup_config.log_level = "INFO"
        startup_config.memory.enabled = False
        startup_config.memory.shutdown_flush_timeout_seconds = 5.0
        startup_config.scheduler.enabled = True
        startup_config.scheduler.multi_instance = False
        startup_config.scheduler.poll_interval_seconds = 5
        startup_config.scheduler.lease_seconds = 120
        startup_config.scheduler.max_concurrent_runs = 3
        # Set explicitly: a bare MagicMock attribute must never reach the
        # per-owner cap the drain query compares against.
        startup_config.scheduler.max_concurrent_runs_per_user = 2
        startup_config.scheduler.queue_timeout_seconds = 3600
        startup_config.run_ownership.grace_seconds = 10
        channel_service = MagicMock()
        channel_service.get_status.return_value = {}
        start_channel_service = AsyncMock(return_value=channel_service)
        scheduler_service = MagicMock()
        scheduler_service.start = AsyncMock(side_effect=RuntimeError("scheduled recovery failed"))
        scheduler_service.stop = AsyncMock()

        with (
            patch("app.gateway.app.get_app_config", return_value=startup_config),
            patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
            patch("app.gateway.app.langgraph_runtime", _langgraph_runtime_with_scheduler_repositories),
            patch("app.gateway.app.auth.close_oidc_service", AsyncMock()),
            patch("app.channels.service.start_channel_service", start_channel_service),
            patch("app.channels.service.stop_channel_service", AsyncMock()),
            patch("app.scheduler.ScheduledTaskService", return_value=scheduler_service) as service_class,
            patch("deerflow.skills.projection.ensure_public_skill_projection"),
            patch("deerflow.agents.memory.get_memory_manager", return_value=MagicMock()),
        ):
            with pytest.raises(RuntimeError, match="scheduled recovery failed"):
                async with lifespan(app):
                    pass

        scheduler_service.start.assert_awaited_once()
        start_channel_service.assert_not_awaited()
        # The startup-captured per-owner cap reaches the service unchanged.
        assert service_class.call_args.kwargs["max_concurrent_runs_per_user"] == 2
        assert service_class.call_args.kwargs["max_concurrent_runs"] == 3

    asyncio.run(scenario())


async def _run_lifespan_with_hanging_stop() -> float:
    """Drive the lifespan context with stop_channel_service hanging forever.

    Returns the elapsed wall-clock seconds.
    """
    from app.gateway.app import _SHUTDOWN_HOOK_TIMEOUT_SECONDS, lifespan

    async def hang_forever() -> None:
        await asyncio.sleep(3600)

    app = FastAPI()
    startup_config = MagicMock()
    startup_config.tenant_bundle = TenantBundleConfig()
    startup_config.ui = UiConfig()
    startup_config.storage_spaces = StorageSpacesConfig()
    startup_config.log_level = "INFO"
    # Keep this test focused on the channel-hang timing: skip the memory drain.
    startup_config.memory.enabled = False
    startup_config.memory.shutdown_flush_timeout_seconds = 5.0
    fake_service = MagicMock()
    fake_service.get_status = MagicMock(return_value={})

    async def fake_start(_startup_config, **_kwargs):
        return fake_service

    close_oidc_service = AsyncMock()

    with (
        patch("app.gateway.app.get_app_config", return_value=startup_config),
        patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
        patch("app.gateway.app.langgraph_runtime", _noop_langgraph_runtime),
        patch("deerflow.skills.projection.ensure_public_skill_projection"),
        patch("app.gateway.app.auth.close_oidc_service", close_oidc_service),
        patch("app.channels.service.start_channel_service", side_effect=fake_start),
        patch("app.channels.service.stop_channel_service", side_effect=hang_forever),
        patch("deerflow.agents.memory.get_memory_manager", return_value=MagicMock()),
    ):
        loop = asyncio.get_event_loop()
        start = loop.time()
        async with lifespan(app):
            pass
        elapsed = loop.time() - start

    close_oidc_service.assert_awaited_once()
    assert _SHUTDOWN_HOOK_TIMEOUT_SECONDS < 30.0, "Timeout constant must stay modest"
    return elapsed


def test_shutdown_is_bounded_when_channel_stop_hangs():
    """Lifespan exit must complete near the configured timeout, not hang."""
    from app.gateway.app import _SHUTDOWN_HOOK_TIMEOUT_SECONDS

    elapsed = asyncio.run(_run_lifespan_with_hanging_stop())

    # Generous upper bound: timeout + 2s slack for scheduling overhead.
    assert elapsed < _SHUTDOWN_HOOK_TIMEOUT_SECONDS + 2.0, f"Lifespan shutdown took {elapsed:.2f}s; expected <= {_SHUTDOWN_HOOK_TIMEOUT_SECONDS + 2.0:.1f}s"
    # Lower bound: the wait_for should actually have waited.
    assert elapsed >= _SHUTDOWN_HOOK_TIMEOUT_SECONDS - 0.5, f"Lifespan exited too quickly ({elapsed:.2f}s); wait_for may not have been invoked."


async def _run_lifespan_with_upload_staging_cleanup():
    from app.gateway.app import lifespan

    app = FastAPI()
    startup_config = SimpleNamespace(log_level="INFO", memory=SimpleNamespace(token_counting="char", enabled=False, shutdown_flush_timeout_seconds=30.0))
    startup_config.storage_spaces = StorageSpacesConfig()
    fake_service = MagicMock()
    fake_service.get_status = MagicMock(return_value={})
    cleanup_upload_staging_files = MagicMock(return_value=2)
    close_oidc_service = AsyncMock()
    stop_channel_service = AsyncMock()

    async def fake_start(_startup_config, **_kwargs):
        return fake_service

    with (
        patch("app.gateway.app.get_app_config", return_value=startup_config),
        patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
        patch("app.gateway.app.langgraph_runtime", _noop_langgraph_runtime),
        patch("deerflow.skills.projection.ensure_public_skill_projection"),
        patch("app.gateway.app.cleanup_stale_upload_staging_files", cleanup_upload_staging_files),
        patch("app.gateway.app.auth.close_oidc_service", close_oidc_service),
        patch("app.channels.service.start_channel_service", side_effect=fake_start),
        patch("app.channels.service.stop_channel_service", stop_channel_service),
    ):
        async with lifespan(app):
            pass

    return cleanup_upload_staging_files, close_oidc_service, stop_channel_service


def test_lifespan_sweeps_upload_staging_files_on_startup():
    cleanup_upload_staging_files, close_oidc_service, stop_channel_service = asyncio.run(_run_lifespan_with_upload_staging_cleanup())

    cleanup_upload_staging_files.assert_called_once_with()
    close_oidc_service.assert_awaited_once()
    stop_channel_service.assert_awaited_once()


def test_personal_mcp_authority_spans_runtime_startup_and_shutdown():
    from deerflow.mcp import personal_access

    events = []
    previous = personal_access._admin_checker

    @asynccontextmanager
    async def checked_runtime(_app, _config):
        checker = personal_access._admin_checker
        assert checker is not None and checker is not previous
        events.append("start")
        try:
            yield
        finally:
            assert personal_access._admin_checker is checker
            events.append("stop")

    with patch(f"{__name__}._noop_langgraph_runtime", checked_runtime):
        asyncio.run(_run_lifespan_with_upload_staging_cleanup())

    assert events == ["start", "stop"]
    assert personal_access._admin_checker is previous


def test_mcp_oauth_token_store_spans_runtime_startup_and_shutdown():
    """Runs drain inside the runtime's exit; a refresh there must still reach the shared store."""
    from deerflow.mcp import oauth_store

    events = []
    store = object()
    previous = oauth_store.get_mcp_oauth_token_store()

    @asynccontextmanager
    async def checked_runtime(_app, _config):
        assert oauth_store.get_mcp_oauth_token_store() is store
        events.append("start")
        try:
            yield
        finally:
            assert oauth_store.get_mcp_oauth_token_store() is store
            events.append("stop")

    with (
        patch(f"{__name__}._noop_langgraph_runtime", checked_runtime),
        patch("app.gateway.mcp_oauth_tokens.build_mcp_oauth_token_store", return_value=store),
    ):
        asyncio.run(_run_lifespan_with_upload_staging_cleanup())

    assert events == ["start", "stop"]
    assert oauth_store.get_mcp_oauth_token_store() is previous


async def _run_lifespan_with_mcp_task_config_snapshot() -> None:
    from app.gateway.app import lifespan
    from deerflow.config.extensions_config import ExtensionsConfig
    from deerflow.mcp.tasks.runtime import McpTaskConfigurationError, validate_mcp_task_config_snapshot

    app = FastAPI()
    startup_config = SimpleNamespace(
        log_level="INFO",
        memory=SimpleNamespace(
            token_counting="char",
            enabled=False,
            shutdown_flush_timeout_seconds=30.0,
        ),
    )
    startup_config.storage_spaces = StorageSpacesConfig()
    startup_extensions = ExtensionsConfig()
    changed_extensions = ExtensionsConfig.model_validate(
        {
            "mcpServers": {
                "reports": {
                    "command": "reports-mcp",
                    "task_toolsets": [
                        {
                            "name": "reports",
                            "submit_tool": "submit_report",
                            "status_tool": "status_report",
                            "cancel_tool": "cancel_report",
                        }
                    ],
                }
            }
        }
    )
    fake_service = MagicMock()
    fake_service.get_status.return_value = {}

    async def fake_start(_startup_config, **_kwargs):
        return fake_service

    with (
        patch("app.gateway.app.get_app_config", return_value=startup_config),
        patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
        patch("app.gateway.app.langgraph_runtime", _noop_langgraph_runtime),
        patch("app.gateway.app.auth.close_oidc_service", AsyncMock()),
        patch("app.channels.service.start_channel_service", side_effect=fake_start),
        patch("app.channels.service.stop_channel_service", AsyncMock()),
        patch("deerflow.skills.projection.ensure_public_skill_projection"),
        patch("deerflow.agents.memory.get_memory_manager", return_value=MagicMock()),
        patch("deerflow.config.extensions_config.ExtensionsConfig.from_file", return_value=startup_extensions),
    ):
        async with lifespan(app):
            with pytest.raises(McpTaskConfigurationError, match="reports.*restart"):
                validate_mcp_task_config_snapshot(changed_extensions)

    validate_mcp_task_config_snapshot(changed_extensions)


def test_lifespan_sets_and_clears_mcp_task_config_snapshot() -> None:
    asyncio.run(_run_lifespan_with_mcp_task_config_snapshot())


async def _run_lifespan_with_memory_flush(
    *,
    enabled: bool,
    flush_return: bool | Exception,
    shutdown_events: list[str] | None = None,
    manager_error: Exception | None = None,
) -> MagicMock:
    """Drive lifespan with a spied memory manager.shutdown_flush.

    Returns the manager mock so the caller can assert the shutdown flush was
    reached (and with what timeout). The host calls ``shutdown_flush``
    unconditionally when memory is enabled -- there is no host-level
    ``pending_count/is_processing`` gate, because the backend short-circuits on
    an idle buffer and keeping the in-flight race inside the backend means the
    host cannot "forget" it (review #6 on the original PR).
    """
    from app.gateway.app import lifespan

    app = FastAPI()
    startup_config = SimpleNamespace(
        log_level="INFO",
        memory=SimpleNamespace(
            token_counting="char",
            enabled=enabled,
            shutdown_flush_timeout_seconds=5.0,
        ),
    )
    startup_config.storage_spaces = StorageSpacesConfig()
    fake_service = MagicMock()
    fake_service.get_status = MagicMock(return_value={})
    close_oidc_service = AsyncMock()
    stop_channel_service = AsyncMock()

    async def fake_start(_startup_config, **_kwargs):
        return fake_service

    manager = MagicMock()
    if isinstance(flush_return, Exception):
        manager.shutdown_flush.side_effect = flush_return
    elif shutdown_events is not None:

        def record_memory_flush(_timeout: float) -> bool:
            shutdown_events.append("memory_flush_started")
            return flush_return

        manager.shutdown_flush.side_effect = record_memory_flush
    else:
        manager.shutdown_flush.return_value = flush_return

    suspend_system_observations = MagicMock()
    if shutdown_events is not None:
        suspend_system_observations.side_effect = lambda: shutdown_events.append("system_observations_suspended")

    with (
        patch("app.gateway.app.get_app_config", return_value=startup_config),
        patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
        patch("app.gateway.app.langgraph_runtime", _noop_langgraph_runtime),
        patch("deerflow.skills.projection.ensure_public_skill_projection"),
        patch("app.gateway.app.auth.close_oidc_service", close_oidc_service),
        patch("app.channels.service.start_channel_service", side_effect=fake_start),
        patch("app.channels.service.stop_channel_service", stop_channel_service),
        patch("deerflow.agents.memory.get_memory_manager", return_value=manager, side_effect=manager_error),
        patch("deerflow.extensions.notify.suspend_extension_system_observations", suspend_system_observations),
    ):
        async with lifespan(app):
            pass

    return manager


def test_lifespan_drains_memory_on_shutdown_with_configured_timeout(caplog) -> None:
    """When memory is enabled, shutdown calls manager.shutdown_flush with the
    configured timeout (asserts the timeout is forwarded, review #3) and logs
    'completed' at INFO when the drain finishes."""
    caplog.set_level(logging.INFO, logger="app.gateway.app")
    manager = asyncio.run(_run_lifespan_with_memory_flush(enabled=True, flush_return=True))
    manager.shutdown_flush.assert_called_once_with(5.0)
    assert any(r.levelno == logging.INFO and "flush completed" in r.message for r in caplog.records)


def test_lifespan_suspends_system_observations_before_memory_flush() -> None:
    """Shutdown-flushed memory calls cannot enqueue observations onto a dying loop."""
    shutdown_events: list[str] = []

    asyncio.run(
        _run_lifespan_with_memory_flush(
            enabled=True,
            flush_return=True,
            shutdown_events=shutdown_events,
        )
    )

    assert shutdown_events == ["system_observations_suspended", "memory_flush_started"]


def test_lifespan_warns_when_memory_flush_does_not_finish(caplog) -> None:
    """A False return (timeout/failure) is the path operators actually see when
    K8s SIGKILLs the drain; the host must log a WARNING (not 'completed'), so
    the loss risk is visible (review #3 False-branch coverage; review #2/#4
    failed-flush semantics)."""
    caplog.set_level(logging.WARNING, logger="app.gateway.app")
    manager = asyncio.run(_run_lifespan_with_memory_flush(enabled=True, flush_return=False))
    manager.shutdown_flush.assert_called_once_with(5.0)
    assert any(r.levelno == logging.WARNING and "did not finish" in r.message for r in caplog.records)
    assert not any("flush completed" in r.message for r in caplog.records)


def test_lifespan_skips_memory_flush_when_disabled() -> None:
    """memory.enabled=False skips the drain entirely."""
    manager = asyncio.run(_run_lifespan_with_memory_flush(enabled=False, flush_return=True))
    manager.shutdown_flush.assert_not_called()


def test_lifespan_closes_memory_manager_when_flush_raises(caplog) -> None:
    """Derived retrieval resources are released even when queue drain fails."""
    manager = asyncio.run(_run_lifespan_with_memory_flush(enabled=True, flush_return=RuntimeError("flush failed")))
    manager.shutdown_flush.assert_called_once_with(5.0)
    manager.close.assert_called_once_with()
    assert "Failed to flush memory queue" in caplog.text and "RuntimeError" in caplog.text
    assert "flush failed" not in caplog.text


def test_lifespan_omits_adapter_creation_details_across_memory_hooks(caplog) -> None:
    error = PermissionError("fixture-adapter-path")
    manager = asyncio.run(_run_lifespan_with_memory_flush(enabled=True, flush_return=True, manager_error=error))
    manager.shutdown_flush.assert_not_called()
    for event, level in (
        ("retrieval index rebuild skipped", logging.WARNING),
        ("tiktoken warm-up skipped", logging.WARNING),
        ("Failed to flush memory queue", logging.ERROR),
    ):
        assert any(r.levelno == level and event in r.message and "PermissionError" in r.message and r.exc_info is None for r in caplog.records)
    assert str(error) not in caplog.text


def test_background_retrieval_failure_omits_exception_detail(caplog) -> None:
    from app.gateway.app import _warm_memory_retrieval

    manager = MagicMock()
    manager.warm_retrieval.side_effect = RuntimeError("fixture-retrieval-detail")
    asyncio.run(_warm_memory_retrieval(manager))
    assert any(r.levelno == logging.WARNING and "retrieval index rebuild skipped" in r.message and "RuntimeError" in r.message and r.exc_info is None for r in caplog.records)
    assert "fixture-retrieval-detail" not in caplog.text


@pytest.mark.parametrize("relevance", [False, True])
def test_background_retrieval_without_an_index_reports_the_search_mode(tmp_path, caplog, relevance) -> None:
    from app.gateway.app import _warm_memory_retrieval
    from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem

    manager = DeerMem(backend_config={"storage_path": str(tmp_path), "retrieval_adapter": "", "token_counting": "char", "retrieval_relevance_enabled": relevance})
    try:
        with caplog.at_level(logging.INFO):
            asyncio.run(_warm_memory_retrieval(manager))
        assert ("relevance ranking" if relevance else "substring search") in caplog.text
        assert "index rebuilt" not in caplog.text
    finally:
        manager.close()


def test_memory_close_failure_omits_adapter_details(caplog) -> None:
    from app.gateway.app import _shutdown_memory_backend

    manager = MagicMock()
    manager.close.side_effect = OSError("fixture-index-path")
    memory = SimpleNamespace(enabled=True, shutdown_flush_timeout_seconds=5.0)
    with patch("app.gateway.app.get_app_config", return_value=SimpleNamespace(memory=memory)), patch("deerflow.agents.memory.get_memory_manager", return_value=manager):
        asyncio.run(_shutdown_memory_backend(retrieval_warm_finished=True))
    assert any(r.levelno == logging.ERROR and "close memory backend" in r.message and "OSError" in r.message and r.exc_info is None for r in caplog.records)
    assert "fixture-index-path" not in caplog.text


# ── startup warm-up log accuracy ────────────────────────────────────────────


async def _run_lifespan_with_warm_return(warm_return: bool | None) -> MagicMock:
    """Drive lifespan with a spied ``manager.warm`` returning ``warm_return``.

    The startup warm block reads the tri-state return: None = nothing to warm
    (logs "skipping"), True = warmed, False = failed (logs WARNING). Returns the
    manager mock so the caller can assert warm was reached.
    """
    from app.gateway.app import lifespan

    app = FastAPI()
    startup_config = SimpleNamespace(
        log_level="INFO",
        memory=SimpleNamespace(
            token_counting="char",
            enabled=False,
            shutdown_flush_timeout_seconds=5.0,
        ),
    )
    startup_config.storage_spaces = StorageSpacesConfig()
    fake_service = MagicMock()
    fake_service.get_status = MagicMock(return_value={})
    close_oidc_service = AsyncMock()
    stop_channel_service = AsyncMock()

    async def fake_start(_startup_config, **_kwargs):
        return fake_service

    manager = MagicMock()
    manager.warm.return_value = warm_return

    with (
        patch("app.gateway.app.get_app_config", return_value=startup_config),
        patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
        patch("app.gateway.app.langgraph_runtime", _noop_langgraph_runtime),
        patch("app.gateway.app.auth.close_oidc_service", close_oidc_service),
        patch("app.channels.service.start_channel_service", side_effect=fake_start),
        patch("app.channels.service.stop_channel_service", stop_channel_service),
        patch("deerflow.agents.memory.get_memory_manager", return_value=manager),
    ):
        async with lifespan(app):
            pass

    return manager


def test_lifespan_logs_skipping_when_backend_has_nothing_to_warm(caplog) -> None:
    """A backend whose warm() returns None (base default -- nothing to warm,
    e.g. noop) logs "skipping" at INFO, not the misleading "warmed successfully"
    (a non-DeerMem backend never touched the tiktoken cache)."""
    caplog.set_level(logging.INFO, logger="app.gateway.app")
    manager = asyncio.run(_run_lifespan_with_warm_return(None))
    manager.warm.assert_called_once_with()
    assert any(r.levelno == logging.INFO and "nothing to warm" in r.message for r in caplog.records)
    assert not any("warmed successfully" in r.message for r in caplog.records)


def test_lifespan_warns_when_warm_returns_false(caplog) -> None:
    """warm()=False means warming was attempted and failed; the host logs a
    WARNING so the operator sees the character-based-fallback degradation."""
    caplog.set_level(logging.WARNING, logger="app.gateway.app")
    manager = asyncio.run(_run_lifespan_with_warm_return(False))
    manager.warm.assert_called_once_with()
    assert any(r.levelno == logging.WARNING and "warm-up failed" in r.message for r in caplog.records)


async def _run_lifespan_with_slow_retrieval_warm() -> float:
    from app.gateway.app import lifespan

    app = FastAPI()
    startup_config = SimpleNamespace(
        log_level="INFO",
        memory=SimpleNamespace(
            token_counting="char",
            enabled=True,
            shutdown_flush_timeout_seconds=5.0,
        ),
    )
    startup_config.storage_spaces = StorageSpacesConfig()
    fake_service = MagicMock()
    fake_service.get_status.return_value = {}
    release_rebuild = threading.Event()
    manager = MagicMock()
    manager.warm_retrieval.side_effect = lambda: release_rebuild.wait(5.0) or True
    manager.warm.return_value = True
    manager.shutdown_flush.return_value = True

    async def fake_start(_startup_config):
        return fake_service

    with (
        patch("app.gateway.app.get_app_config", return_value=startup_config),
        patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
        patch("app.gateway.app.langgraph_runtime", _noop_langgraph_runtime),
        patch("app.gateway.app.auth.close_oidc_service", AsyncMock()),
        patch("app.channels.service.start_channel_service", side_effect=fake_start),
        patch("app.channels.service.stop_channel_service", AsyncMock()),
        patch("deerflow.agents.memory.get_memory_manager", return_value=manager),
    ):
        context = lifespan(app)
        loop = asyncio.get_running_loop()
        started_at = loop.time()
        try:
            await asyncio.wait_for(context.__aenter__(), timeout=1.0)
            startup_elapsed = loop.time() - started_at
        finally:
            release_rebuild.set()
        await context.__aexit__(None, None, None)
    return startup_elapsed


def test_lifespan_does_not_wait_for_retrieval_rebuild_before_serving() -> None:
    assert asyncio.run(_run_lifespan_with_slow_retrieval_warm()) < 1.0


async def _run_shutdown_with_blocked_retrieval_warm() -> tuple[float, MagicMock]:
    from app.gateway.app import lifespan

    app = FastAPI()
    startup_config = SimpleNamespace(
        log_level="INFO",
        memory=SimpleNamespace(
            token_counting="char",
            enabled=True,
            shutdown_flush_timeout_seconds=5.0,
        ),
    )
    startup_config.storage_spaces = StorageSpacesConfig()
    fake_service = MagicMock()
    fake_service.get_status.return_value = {}
    rebuild_started = threading.Event()
    release_rebuild = threading.Event()
    manager = MagicMock()

    def block_rebuild() -> bool:
        rebuild_started.set()
        release_rebuild.wait(5.0)
        return True

    manager.warm_retrieval.side_effect = block_rebuild
    manager.warm.return_value = True
    manager.shutdown_flush.return_value = True

    async def fake_start(_startup_config, **_kwargs):
        return fake_service

    with (
        patch("app.gateway.app.get_app_config", return_value=startup_config),
        patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
        patch("app.gateway.app.langgraph_runtime", _noop_langgraph_runtime),
        patch("app.gateway.app._RETRIEVAL_WARM_SHUTDOWN_TIMEOUT_SECONDS", 0.01),
        patch("app.gateway.app.auth.close_oidc_service", AsyncMock()),
        patch("app.channels.service.start_channel_service", side_effect=fake_start),
        patch("app.channels.service.stop_channel_service", AsyncMock()),
        patch("deerflow.agents.memory.get_memory_manager", return_value=manager),
    ):
        context = lifespan(app)
        await context.__aenter__()
        assert await asyncio.to_thread(rebuild_started.wait, 1.0)
        loop = asyncio.get_running_loop()
        started_at = loop.time()
        try:
            await context.__aexit__(None, None, None)
        finally:
            release_rebuild.set()
        shutdown_elapsed = loop.time() - started_at

    return shutdown_elapsed, manager


def test_lifespan_preserves_flush_budget_when_retrieval_warm_is_still_running() -> None:
    shutdown_elapsed, manager = asyncio.run(_run_shutdown_with_blocked_retrieval_warm())

    assert shutdown_elapsed < 1.0
    manager.shutdown_flush.assert_called_once_with(5.0)
    manager.close.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("worker_enabled", [False, True])
async def test_lifespan_recovers_bound_batches_before_starting_the_worker(monkeypatch, worker_enabled, batch_repository):
    import deerflow.extensions as extensions
    from app.gateway.app import lifespan
    from app.subagent_batches.service import batch_owner_allowed
    from deerflow.config.subagent_batches_config import SubagentBatchesConfig
    from deerflow.config.subagent_runtime_config import SubagentRuntimeConfig
    from deerflow.extensions.registry import ExtensionRegistry

    app = FastAPI()
    snapshot = ExtensionRegistry().build()
    app.state.extensions = snapshot
    monkeypatch.setattr(extensions, "_loaded", ExtensionRegistry().build())
    startup_config = MagicMock()
    startup_config.tenant_bundle = TenantBundleConfig()
    startup_config.ui = UiConfig()
    startup_config.storage_spaces = StorageSpacesConfig()
    startup_config.log_level = "INFO"
    startup_config.memory.enabled = False
    startup_config.scheduler.enabled = False
    startup_config.mcp_tasks.enabled = False
    startup_config.subagent_batches = SubagentBatchesConfig(enabled=worker_enabled)
    startup_config.subagent_runtime = SubagentRuntimeConfig()
    channel_service = MagicMock()
    channel_service.get_status.return_value = {}

    scoped = {"version": 1, "kind": "agent_conversation", "instance_id": "employee", "principal": {"source": "session", "system_role": "user", "oauth_provider": None, "oauth_id": None, "token_version": 1}}
    items = [{"key": "part", "prompt": "Check the document"}]
    from sqlalchemy import update

    from deerflow.persistence.subagent_batches.model import SubagentBatchRow

    # An installed earlier writer may have left this scope on disk.
    await create_batch(batch_repository, items, batch_id="bound", submission_key="bound", execution_spec={})
    async with batch_repository._sf.begin() as session:
        await session.execute(update(SubagentBatchRow).where(SubagentBatchRow.id == "bound").values(execution_spec={"scope": scoped}))
    await create_batch(batch_repository, items, batch_id="personal", submission_key="personal", execution_spec={})

    async def check_settled():
        assert (await batch_repository.get_batch("bound", user_id="owner"))["status"] == "cancelled"
        assert (await batch_repository.get_batch("personal", user_id="owner"))["status"] == "queued"

    worker_start = AsyncMock(side_effect=check_settled)

    @asynccontextmanager
    async def runtime(app, _config):
        app.state.subagent_batch_repo = batch_repository
        yield

    with (
        # Account bootstrap caches the repository and provider for this temporary database.
        patch("app.gateway.deps._cached_repo", None),
        patch("app.gateway.deps._cached_local_provider", None),
        patch("app.gateway.app.get_app_config", return_value=startup_config),
        patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
        patch("app.gateway.app.langgraph_runtime", runtime),
        patch("app.gateway.app.auth.close_oidc_service", AsyncMock()),
        patch("app.channels.service.start_channel_service", AsyncMock(return_value=channel_service)),
        patch("app.channels.service.stop_channel_service", AsyncMock()),
        patch("deerflow.skills.projection.ensure_public_skill_projection"),
        patch("deerflow.agents.memory.get_memory_manager", return_value=MagicMock()),
        patch("deerflow.subagents.batch_service.SubagentBatchService.start", worker_start),
        patch("deerflow.subagents.batch_service.SubagentBatchService.stop", AsyncMock()),
    ):
        async with lifespan(app):
            await check_settled()
            assert worker_start.await_count == int(worker_enabled)
            assert app.state.subagent_batches_available is worker_enabled
            assert app.state.subagent_batch_service._extensions is snapshot
            assert app.state.subagent_batch_service._owner_access is batch_owner_allowed
            assert app.state.subagent_batch_service._classify_submission == app.state.batch_continuations.admit_submission


def _gateway_lifespan_patches(startup_config, *, pool=None, browser_manager=None):
    """Common patch set for driving the Gateway lifespan in a unit test."""
    channel_service = MagicMock()
    channel_service.get_status.return_value = {}
    patches = [
        patch("app.gateway.app.get_app_config", return_value=startup_config),
        patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
        patch("app.gateway.app.langgraph_runtime", _noop_langgraph_runtime),
        patch("app.gateway.app.auth.close_oidc_service", AsyncMock()),
        patch("app.channels.service.start_channel_service", AsyncMock(return_value=channel_service)),
        patch("app.channels.service.stop_channel_service", AsyncMock()),
        patch("deerflow.skills.projection.ensure_public_skill_projection"),
        patch("deerflow.agents.memory.get_memory_manager", return_value=MagicMock()),
    ]
    if pool is not None:
        patches.append(patch("deerflow.mcp.session_pool.get_session_pool", return_value=pool))
    if browser_manager is not None:
        patches.append(
            patch(
                "deerflow.community.browser_automation.get_browser_session_manager",
                return_value=browser_manager,
            )
        )
    return patches


@asynccontextmanager
async def _lifespan_with_run_drain(manager, events, *, finalize=None, enabled=True):
    from app.gateway.app import lifespan
    from deerflow.runtime import RunManager, RunStatus

    runs = RunManager()
    drain_started = asyncio.Event()

    async def finish_run():
        await asyncio.wait_for(drain_started.wait(), timeout=5)
        await finalize()
        events.append("target_enqueued")

    @asynccontextmanager
    async def runtime(_app, _config):
        drained = False

        async def drain_runs():
            nonlocal drained
            if drained:
                return
            drained = True
            events.append("drain_start")
            drain_started.set()
            await runs.shutdown(timeout=1.0)
            events.append("drain_end")

        try:
            yield drain_runs
        finally:
            # Mirror the runtime fallback, including on the old flush-first path.
            await drain_runs()

    config = SimpleNamespace(log_level="INFO", memory=SimpleNamespace(enabled=enabled, token_counting="char", shutdown_flush_timeout_seconds=5.0), storage_spaces=StorageSpacesConfig())
    task = None
    try:
        with ExitStack() as stack:
            for patcher in _gateway_lifespan_patches(config):
                stack.enter_context(patcher)
            stack.enter_context(patch("app.gateway.app.langgraph_runtime", runtime))
            stack.enter_context(patch("deerflow.agents.memory.get_memory_manager", return_value=manager))
            stack.enter_context(patch("deerflow.extensions.notify.suspend_extension_system_observations", side_effect=lambda: events.append("system_observations_suspended")))
            async with lifespan(FastAPI()):
                if finalize is not None:
                    # Terminal workers are still awaited, but not cancelled.
                    record = await runs.create("target")
                    await runs.set_status(record.run_id, RunStatus.success)
                    record.task = task = asyncio.create_task(finish_run())
                yield stack
    finally:
        drain_started.set()
        if task is not None:
            await asyncio.wait_for(task, timeout=2)


@pytest.mark.asyncio
async def test_lifespan_drains_inflight_runs_before_memory_flush_and_close(tmp_path, caplog):
    from langchain_core.messages import AIMessage, HumanMessage

    from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem

    events = []
    seed_extracting = threading.Event()
    release_seed = threading.Event()
    writes_after_close = []
    processing_at_enqueue = []
    config = {"storage_path": str(tmp_path), "debounce_seconds": 300, "token_counting": "char"}

    class ObservedDeerMem(DeerMem):
        def shutdown_flush(self, timeout):
            events.append("flush_start")
            release_seed.set()
            completed = super().shutdown_flush(timeout)
            events.append("flush_end")
            return completed

        def close(self):
            events.append("close")
            super().close()

    manager = ObservedDeerMem(backend_config=config)

    def extract(*, thread_id, messages, **kwargs):
        if thread_id == "seed":
            seed_extracting.set()
            assert release_seed.wait(10), "shutdown never released the seed extraction"
        manager.create_fact(messages[0].content)
        return True

    async def finalize():
        if "close" in events:
            writes_after_close.append("target")
        processing_at_enqueue.append(manager._queue.is_processing)
        await manager.aadd("target", [HumanMessage(content="User prefers cedar"), AIMessage(content="Noted.")])
        assert manager._queue.pending_count == 1

    caplog.set_level(logging.INFO, logger="app.gateway.app")
    with patch.object(manager._updater, "update_memory", side_effect=extract):
        try:
            async with _lifespan_with_run_drain(manager, events, finalize=finalize):
                manager._queue.add_nowait("seed", [HumanMessage(content="User prefers maple")])
                assert await asyncio.to_thread(seed_extracting.wait, 5)
                assert manager._queue.is_processing
        finally:
            release_seed.set()
            if manager._queue.is_processing:
                await asyncio.to_thread(manager._queue.flush_sync, 5.0)
            manager._queue.clear()
            if "close" not in events:
                DeerMem.close(manager)

    assert events == ["drain_start", "target_enqueued", "drain_end", "system_observations_suspended", "flush_start", "flush_end", "close"]
    assert processing_at_enqueue == [True]
    assert not writes_after_close
    assert any(r.levelno == logging.INFO and "flush completed" in r.getMessage() for r in caplog.records)
    assert not any(r.levelno == logging.WARNING and "did not finish" in r.getMessage() for r in caplog.records)
    reopened = DeerMem(backend_config=config)
    try:
        assert {fact["content"] for fact in reopened.get_memory()["facts"]} == {"User prefers maple", "User prefers cedar"}
    finally:
        reopened.close()


@pytest.mark.asyncio
async def test_lifespan_drains_runs_before_close_on_flush_memory_backend():
    events = []
    persisted = []
    dropped_after_flush = []

    class CloseOnFlush:
        closed = False

        def warm(self):
            return None

        async def aadd(self, thread_id, messages):
            if self.closed:
                dropped_after_flush.append(thread_id)
                return
            persisted.extend(messages)

        def shutdown_flush(self, timeout):
            events.append("flush_start")
            self.closed = True
            return True

    manager = CloseOnFlush()
    async with _lifespan_with_run_drain(manager, events, finalize=lambda: manager.aadd("target", ["User prefers cedar"])):
        pass

    assert events.count("flush_start") == 1
    assert not dropped_after_flush
    assert persisted == ["User prefers cedar"]
    assert events.index("drain_end") < events.index("flush_start")


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["memory_enabled", "memory_disabled", "config_error", "drain_error", "flush_error", "retrieval_warm_timeout"])
async def test_lifespan_drain_runs_once_across_memory_shutdown_outcomes(case, caplog):
    events = []
    warm_started = asyncio.Event()
    release_warm = asyncio.Event()
    warm_task = None

    async def warm(_manager):
        nonlocal warm_task
        warm_task = asyncio.current_task()
        warm_started.set()
        await asyncio.wait_for(release_warm.wait(), timeout=5)

    def flush(timeout):
        events.append("flush_start")
        if case == "flush_error":
            raise RuntimeError("injected flush error")
        return True

    manager = MagicMock()
    manager.shutdown_flush.side_effect = flush
    if case != "retrieval_warm_timeout":
        manager.warm_retrieval = None
    try:
        with patch("app.gateway.app._warm_memory_retrieval", warm), patch("app.gateway.app._RETRIEVAL_WARM_SHUTDOWN_TIMEOUT_SECONDS", 0):
            async with _lifespan_with_run_drain(manager, events, enabled=case != "memory_disabled") as stack:
                if case == "drain_error":
                    shutdown = stack.enter_context(patch("deerflow.runtime.RunManager.shutdown", side_effect=RuntimeError("injected drain error")))
                    manager.close.side_effect = lambda: events.append("close")
                if case == "config_error":
                    stack.enter_context(patch("app.gateway.app.get_app_config", side_effect=RuntimeError("injected config error")))
                if case == "retrieval_warm_timeout":
                    await asyncio.wait_for(warm_started.wait(), timeout=2)
    finally:
        release_warm.set()
        if warm_task is not None:
            await asyncio.wait_for(warm_task, timeout=2)

    if case == "drain_error":
        shutdown.assert_awaited_once()
        assert "Failed to drain in-flight runs before memory shutdown" in caplog.text
        assert events == ["drain_start", "system_observations_suspended", "flush_start", "close"]
        return
    assert events.count("drain_start") == events.count("drain_end") == 1
    assert events.index("drain_end") < events.index("system_observations_suspended")
    if case in {"config_error", "flush_error"}:
        assert "Failed to flush memory queue on shutdown" in caplog.text
    if case in {"memory_disabled", "config_error"}:
        manager.shutdown_flush.assert_not_called()
        manager.close.assert_not_called()
    else:
        manager.shutdown_flush.assert_called_once_with(5.0)
        assert events.index("drain_end") < events.index("flush_start")
        if case == "retrieval_warm_timeout":
            assert "index rebuild is still running" in caplog.text
            manager.close.assert_not_called()
        else:
            manager.close.assert_called_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize("redis_mode", ["cluster", "standalone"])
async def test_lifespan_warms_cluster_sandbox_provider_off_loop(monkeypatch, redis_mode):
    from app.gateway.app import lifespan
    from deerflow.config.sandbox_config import SandboxOwnershipConfig
    from deerflow.sandbox import sandbox_provider

    config = MagicMock()
    config.log_level = "INFO"
    config.memory.enabled = False
    config.sandbox.ownership = SandboxOwnershipConfig(type="redis", redis_mode=redis_mode)
    config.tenant_bundle = TenantBundleConfig()
    config.ui = UiConfig()
    config.storage_spaces = StorageSpacesConfig()
    loop_thread = threading.get_ident()
    construction_threads = []
    provider = MagicMock()

    def build_provider():
        construction_threads.append(threading.get_ident())
        return provider

    monkeypatch.setattr(sandbox_provider, "_default_sandbox_provider", None)
    monkeypatch.setattr(sandbox_provider, "get_app_config", lambda: config)
    monkeypatch.setattr(sandbox_provider, "resolve_class", lambda *_: build_provider)
    pool = MagicMock(close_all=AsyncMock())
    with ExitStack() as stack:
        for patcher in _gateway_lifespan_patches(config, pool=pool):
            stack.enter_context(patcher)
        async with lifespan(FastAPI()):
            if redis_mode == "cluster":
                assert sandbox_provider.get_initialized_sandbox_provider() is provider
                assert sandbox_provider.get_sandbox_provider() is provider
                assert len(construction_threads) == 1
                assert construction_threads[0] != loop_thread
            else:
                assert sandbox_provider.get_initialized_sandbox_provider() is None

    assert provider.shutdown.call_count == (1 if redis_mode == "cluster" else 0)


@pytest.mark.asyncio
@pytest.mark.skipif(not hasattr(signal, "SIGHUP"), reason="SIGHUP is POSIX-only")
@pytest.mark.parametrize("backend", ["aio", "e2b"])
async def test_cluster_warmup_preserves_sighup_cleanup(monkeypatch, backend):
    from redis import RedisCluster
    from redis.cluster import NodesManager

    from app.gateway.app import lifespan
    from deerflow.community.aio_sandbox import AioSandboxProvider
    from deerflow.community.e2b_sandbox import E2BSandboxProvider
    from deerflow.config.sandbox_config import SandboxOwnershipConfig
    from deerflow.sandbox import sandbox_provider

    config = MagicMock()
    config.log_level = "INFO"
    config.memory.enabled = False
    config.sandbox.ownership = SandboxOwnershipConfig(type="redis", redis_mode="cluster", redis_url="redis://seed:7000/0")
    config.tenant_bundle = TenantBundleConfig()
    config.ui = UiConfig()
    config.storage_spaces = StorageSpacesConfig()
    discovery_threads = []

    def discover(manager):
        discovery_threads.append(threading.current_thread())
        manager.default_node = next(iter(manager.startup_nodes.values()))

    monkeypatch.setattr(NodesManager, "initialize", discover)
    monkeypatch.setattr(RedisCluster, "command", lambda self: {})
    cls = AioSandboxProvider if backend == "aio" else E2BSandboxProvider
    monkeypatch.setattr(cls, "_load_config", lambda self: dict(ownership=config.sandbox.ownership, idle_timeout=0, replicas=1, overflow_policy="reject", reconciliation_max_seconds=1))
    if backend == "aio":
        monkeypatch.setattr(cls, "_create_backend", lambda self: MagicMock())
        monkeypatch.setattr(cls, "_reconcile_orphans", lambda self: None)
    else:
        monkeypatch.setattr(cls, "_start_maintenance_threads", lambda self: None)
    monkeypatch.setattr(sandbox_provider, "_default_sandbox_provider", None)
    monkeypatch.setattr(sandbox_provider, "get_app_config", lambda: config)
    monkeypatch.setattr(sandbox_provider, "resolve_class", lambda *_: cls)

    forwarded = []

    def previous(signum, frame):
        forwarded.append(signum)

    with ExitStack() as stack:
        stack.callback(signal.signal, signal.SIGHUP, signal.signal(signal.SIGHUP, previous))
        stop_handlers = [signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)]
        for patcher in _gateway_lifespan_patches(config, pool=MagicMock(close_all=AsyncMock())):
            stack.enter_context(patcher)
        async with lifespan(FastAPI()):
            provider = sandbox_provider.get_sandbox_provider()
            assert discovery_threads and threading.main_thread() not in discovery_threads
            assert [signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)] == stop_handlers
            handler = signal.getsignal(signal.SIGHUP)
            assert callable(handler) and handler is not previous
            with patch.object(provider, "shutdown", wraps=provider.shutdown) as shutdown:
                signal.raise_signal(signal.SIGHUP)
                shutdown.assert_called_once_with()
            assert forwarded == [signal.SIGHUP]
        assert signal.getsignal(signal.SIGHUP) is previous


def test_lifespan_closes_pooled_mcp_sessions_on_shutdown():
    """Pooled MCP sessions must be closed while the worker is still shutting down.

    Each pooled session owns a live transport (a stdio subprocess, or an
    SSE/HTTP connection) held by a dedicated owner task. Nothing else can reach
    that task once the event loop stops, so lifespan shutdown is the only place
    its ``__aexit__`` can run. The browser session manager is closed here for
    the same reason; the MCP pool used to be skipped.
    """
    from app.gateway.app import lifespan

    async def scenario():
        app = FastAPI()
        startup_config = MagicMock()
        startup_config.tenant_bundle = TenantBundleConfig()
        startup_config.ui = UiConfig()
        startup_config.storage_spaces = StorageSpacesConfig()
        startup_config.log_level = "INFO"
        startup_config.memory.enabled = False
        startup_config.memory.shutdown_flush_timeout_seconds = 5.0
        pool = MagicMock()
        pool.close_all = AsyncMock()

        with ExitStack() as stack:
            for patcher in _gateway_lifespan_patches(startup_config, pool=pool):
                stack.enter_context(patcher)
            async with lifespan(app):
                pass

        pool.close_all.assert_awaited_once()

    asyncio.run(scenario())


def test_lifespan_lets_an_app_leave_its_workspaces_only_once_the_key_is_there():
    """The tokens that wait are encrypted, and a store resolved without the key would stay the process's own."""
    from app.gateway.app import lifespan
    from app.gateway.routers import channel_connections

    async def scenario():
        app = FastAPI()
        startup_config = MagicMock(tenant_bundle=TenantBundleConfig(), ui=UiConfig(), storage_spaces=StorageSpacesConfig(), log_level="INFO")
        startup_config.memory.enabled = False
        startup_config.memory.shutdown_flush_timeout_seconds = 5.0
        cipher, store, given = object(), object(), []

        def resolve(_config, *, cipher):
            return (store, cipher)

        with ExitStack() as stack:
            for patcher in _gateway_lifespan_patches(startup_config):
                stack.enter_context(patcher)
            stack.enter_context(patch("app.gateway.app._load_credentials_cipher", AsyncMock(return_value=cipher)))
            stack.enter_context(patch("app.connections.chat_leaving.watch_leaving", lambda service, open_store: given.append((service, open_store, getattr(app.state, "credentials_cipher", None)))))
            stack.enter_context(patch("app.channels.service.get_channel_service", return_value=None))
            stack.enter_context(patch.object(channel_connections, "resolve_runtime_config_store", resolve))
            stack.enter_context(patch.object(channel_connections, "_get_app_config", lambda: startup_config))
            async with lifespan(app):
                [(service, open_store, key)] = given
                assert service is app.state.connection_service and key is cipher
                assert await open_store() == (store, cipher)

    asyncio.run(scenario())


@pytest.mark.asyncio
async def test_all_long_running_tasks_that_do_not_end_take_one_time_limit_together(caplog):
    """The stop grace period covers that limit once, and the Gateway goes on without them."""
    from app.gateway import run_input_cleanup
    from app.gateway.app import lifespan
    from app.gateway.routers import company_model_keys
    from deerflow.utils.task_end import END_SECONDS

    over = asyncio.Event()

    async def stay(*_args):
        while not over.is_set():
            try:
                await over.wait()
            except asyncio.CancelledError:
                pass

    app = FastAPI()
    app.state.run_store = None
    startup_config = MagicMock(tenant_bundle=TenantBundleConfig(), ui=UiConfig(), storage_spaces=StorageSpacesConfig(), log_level="INFO")
    startup_config.memory.enabled = False
    loop, key_test = asyncio.get_running_loop(), asyncio.create_task(stay(), name="key-test")
    left_sessions, asking = (asyncio.create_task(stay(), name=name) for name in ("left-sessions", "asks-again-and-again"))
    with ExitStack() as stack:
        for patcher in _gateway_lifespan_patches(startup_config):
            stack.enter_context(patcher)
        stack.enter_context(patch.object(run_input_cleanup, "cleanup_abandoned_queued_uploads", stay))
        stack.enter_context(patch.object(company_model_keys, "_RUNNING", {key_test}))
        async with lifespan(app):
            app.state.left_sessions_task = left_sessions
            app.state.connection_service.tasks.append(asking)
            await asyncio.sleep(0)
            began = loop.time()
        took = loop.time() - began
    named = {name for name in ("queued-upload-cleanup", "key-test", "left-sessions", "asks-again-and-again") if any(record.getMessage().startswith(name + " did not end") for record in caplog.records)}
    over.set()
    await asyncio.gather(key_test, left_sessions, asking)
    assert len(named) == 4
    assert END_SECONDS - 0.5 <= took < 2 * END_SECONDS


def test_lifespan_continues_when_mcp_close_fails():
    """A failing MCP close must not abort the remaining shutdown hooks.

    Shutdown is best-effort by design: every hook is isolated so one broken
    teardown cannot strand the others.
    """
    from app.gateway.app import lifespan

    async def scenario():
        app = FastAPI()
        startup_config = MagicMock()
        startup_config.tenant_bundle = TenantBundleConfig()
        startup_config.ui = UiConfig()
        startup_config.storage_spaces = StorageSpacesConfig()
        startup_config.log_level = "INFO"
        startup_config.memory.enabled = False
        startup_config.memory.shutdown_flush_timeout_seconds = 5.0
        pool = MagicMock()
        pool.close_all = AsyncMock(side_effect=RuntimeError("close failed"))
        browser_manager = MagicMock()
        browser_manager.close_all_sessions = AsyncMock(return_value=0)

        with ExitStack() as stack:
            for patcher in _gateway_lifespan_patches(startup_config, pool=pool, browser_manager=browser_manager):
                stack.enter_context(patcher)
            async with lifespan(app):
                pass

        pool.close_all.assert_awaited_once()
        browser_manager.close_all_sessions.assert_awaited_once()

    asyncio.run(scenario())


def test_lifespan_closes_mcp_sessions_created_during_run_drain():
    """An active run can acquire a session after other shutdown hooks begin."""
    from app.gateway.app import lifespan
    from deerflow.mcp.session_pool import MCPSessionPool
    from deerflow.runtime import RunManager, RunStatus

    async def scenario():
        app = FastAPI()
        startup_config = MagicMock()
        startup_config.tenant_bundle = TenantBundleConfig()
        startup_config.ui = UiConfig()
        startup_config.storage_spaces = StorageSpacesConfig()
        startup_config.log_level = "INFO"
        startup_config.memory.enabled = False
        startup_config.memory.shutdown_flush_timeout_seconds = 5.0
        pool = MCPSessionPool()
        run_manager = RunManager()
        record = await run_manager.create("mcp-shutdown-race")
        await run_manager.set_status(record.run_id, RunStatus.running)
        resume = asyncio.Event()
        session_created = asyncio.Event()
        transport_closed = asyncio.Event()

        class SessionContext:
            async def __aenter__(self):
                self.owner = asyncio.current_task()
                return SimpleNamespace(initialize=AsyncMock())

            async def __aexit__(self, *_args):
                assert asyncio.current_task() is self.owner
                transport_closed.set()

        async def active_run():
            await resume.wait()
            await pool.get_session("server", "thread", {"transport": "stdio", "command": "unused"})
            session_created.set()
            await asyncio.Event().wait()

        @asynccontextmanager
        async def runtime(_app, _config):
            record.task = asyncio.create_task(active_run())
            try:
                yield
            finally:
                await run_manager.shutdown(timeout=1.0)

        async def shutdown_memory_backend(**_kwargs):
            # This hook runs before langgraph_runtime drains the active run.
            resume.set()
            await asyncio.wait_for(session_created.wait(), timeout=5)

        try:
            with ExitStack() as stack:
                for patcher in _gateway_lifespan_patches(startup_config, pool=pool):
                    stack.enter_context(patcher)
                stack.enter_context(patch("app.gateway.app.langgraph_runtime", runtime))
                stack.enter_context(patch("app.gateway.app._shutdown_memory_backend", shutdown_memory_backend))
                stack.enter_context(patch("deerflow.mcp.session_pool.open_local_session", side_effect=lambda _connection: SessionContext()))
                async with lifespan(app):
                    pass

            assert record.task is not None and record.task.done()
            assert transport_closed.is_set()
            assert not pool._entries
        finally:
            resume.set()
            if record.task is not None and not record.task.done():
                record.task.cancel()
                await asyncio.gather(record.task, return_exceptions=True)
            await pool.close_all()

    asyncio.run(scenario())


# ── notification delivery worker wiring (issue #4254) ───────────────────────


@asynccontextmanager
async def _langgraph_with_scheduled_repos(app, _startup_config):
    app.state.scheduled_task_repo = MagicMock()
    app.state.scheduled_task_run_repo = MagicMock()
    yield


def _notification_startup_config(*, channel_connections_enabled: bool = True):
    from deerflow.config.channel_connections_config import ChannelConnectionsConfig

    return SimpleNamespace(
        log_level="INFO",
        memory=SimpleNamespace(token_counting="char", enabled=False, shutdown_flush_timeout_seconds=5.0),
        scheduler=SimpleNamespace(
            enabled=False,
            poll_interval_seconds=5,
            lease_seconds=30,
            max_concurrent_runs=1,
            max_concurrent_runs_per_user=2,
            multi_instance=False,
            queue_timeout_seconds=3600,
            # HartMesh's wall-clock bound on a scheduled run (run_time_bound).
            max_run_seconds=None,
            synth_max_run_seconds=None,
        ),
        run_ownership=SimpleNamespace(grace_seconds=30),
        channel_connections=ChannelConnectionsConfig.model_validate({"enabled": channel_connections_enabled}),
        # HartMesh's lifespan also opens its Storage Spaces resources (off here).
        storage_spaces=StorageSpacesConfig(),
    )


async def _run_lifespan_with_notification_worker(*, channel_service_available: bool, visible_only_after_start: bool = False):
    from app.gateway.app import lifespan

    app = FastAPI()
    startup_config = _notification_startup_config()
    close_oidc_service = AsyncMock()
    stop_channel_service = AsyncMock()
    fake_service = MagicMock()
    fake_service.get_status = MagicMock(return_value={})
    worker_start = AsyncMock()
    worker_stop = AsyncMock()
    worker_instance = MagicMock()
    worker_instance.start = worker_start
    worker_instance.stop = worker_stop
    scheduled_service = MagicMock()
    scheduled_service.start = AsyncMock()
    scheduled_service.stop = AsyncMock()
    session_factory = MagicMock()
    shutdown_events: list[str] = []

    channel_service_started = False

    async def fake_start(_startup_config, **_kwargs):
        nonlocal channel_service_started
        channel_service_started = True
        return fake_service

    def fake_get_channel_service():
        # The real accessor returns None until start_channel_service() has run.
        if not channel_service_available or (visible_only_after_start and not channel_service_started):
            return None
        return fake_service

    async def record_worker_stop():
        shutdown_events.append("worker")

    async def record_channel_stop():
        shutdown_events.append("channels")

    worker_stop.side_effect = record_worker_stop
    stop_channel_service.side_effect = record_channel_stop
    worker_factory = MagicMock(return_value=worker_instance)

    with (
        patch("app.gateway.app.get_app_config", return_value=startup_config),
        # A real log level here would reconfigure process logging for every later test.
        patch("app.gateway.app.configure_logging"),
        patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
        patch("app.gateway.app.langgraph_runtime", _langgraph_with_scheduled_repos),
        patch("app.gateway.app._ensure_admin_user", AsyncMock()),
        patch("deerflow.skills.projection.ensure_public_skill_projection"),
        patch("app.gateway.app.auth.close_oidc_service", close_oidc_service),
        patch("app.channels.service.start_channel_service", side_effect=fake_start),
        patch("app.channels.service.get_channel_service", side_effect=fake_get_channel_service),
        patch("app.channels.service.stop_channel_service", stop_channel_service),
        patch("deerflow.persistence.engine.get_session_factory", return_value=session_factory),
        patch("app.scheduler.ScheduledTaskService", return_value=scheduled_service),
        patch("app.scheduler.notification_delivery.NotificationDeliveryWorker", worker_factory),
        patch("deerflow.persistence.run.RunRepository"),
    ):
        async with lifespan(app):
            worker_on_app = getattr(app.state, "notification_delivery_worker", None)
        worker_instance.factory_kwargs = worker_factory.call_args.kwargs if worker_factory.call_args else None
        return worker_start, worker_stop, stop_channel_service, worker_on_app, shutdown_events, scheduled_service


def test_lifespan_skips_notification_worker_when_channel_service_missing(caplog) -> None:
    caplog.set_level(logging.WARNING, logger="app.gateway.app")
    worker_start, worker_stop, stop_channel_service, worker_on_app, _shutdown_events, scheduled_service = asyncio.run(_run_lifespan_with_notification_worker(channel_service_available=False))

    worker_start.assert_not_awaited()
    assert worker_on_app is None
    assert any("write-only outbox" in record.message for record in caplog.records)
    # The enqueue side was wired with the scheduler; without delivery it is switched off again.
    scheduled_service.detach_notification_outbox.assert_called_once_with()
    stop_channel_service.assert_awaited_once()


def test_lifespan_starts_notification_worker_when_enqueue_and_channel_are_wired() -> None:
    worker_start, worker_stop, stop_channel_service, worker_on_app, shutdown_events, scheduled_service = asyncio.run(_run_lifespan_with_notification_worker(channel_service_available=True))

    worker_start.assert_awaited_once()
    assert worker_on_app is not None
    # The worker re-checks the target's connection at delivery time, so it
    # must be handed the connection repository's lookup, not left unwired.
    resolve_connections = worker_on_app.factory_kwargs["resolve_connections"]
    assert resolve_connections is not None
    assert getattr(resolve_connections, "__name__", None) == "list_connections"
    # A switched-off chat app sends nothing: the worker asks the channel service.
    assert worker_on_app.factory_kwargs["delivery_allowed"]._mock_new_name == "delivery_allowed"
    # Notices of owners without a UI language preference use channel_connections.notification_locale.
    assert worker_on_app.factory_kwargs["default_locale"] == "en-US"
    scheduled_service.detach_notification_outbox.assert_not_called()
    worker_stop.assert_awaited_once()
    stop_channel_service.assert_awaited_once()
    assert shutdown_events.index("worker") < shutdown_events.index("channels")


def test_lifespan_wires_notifications_after_the_channel_service_starts() -> None:
    # The lifespan starts the scheduler before the channel service (#5035), so the
    # outbox has to look the channel service up after that start.
    worker_start, worker_stop, _stop_channel_service, worker_on_app, _shutdown_events, scheduled_service = asyncio.run(_run_lifespan_with_notification_worker(channel_service_available=True, visible_only_after_start=True))

    worker_start.assert_awaited_once()
    assert worker_on_app is not None
    scheduled_service.detach_notification_outbox.assert_not_called()
    worker_stop.assert_awaited_once()


def test_lifespan_detaches_the_outbox_when_the_delivery_worker_cannot_start() -> None:
    from app.gateway.app import lifespan

    app = FastAPI()
    scheduled_service = MagicMock()
    scheduled_service.start = AsyncMock()
    scheduled_service.stop = AsyncMock()
    worker_instance = MagicMock()
    worker_instance.start = AsyncMock(side_effect=RuntimeError("worker cannot start"))
    fake_service = MagicMock()
    fake_service.get_status = MagicMock(return_value={})

    async def run() -> None:
        with (
            patch("app.gateway.app.get_app_config", return_value=_notification_startup_config()),
            patch("app.gateway.app.configure_logging"),
            patch("app.gateway.app.get_gateway_config", return_value=MagicMock(host="x", port=0)),
            patch("app.gateway.app.langgraph_runtime", _langgraph_with_scheduled_repos),
            patch("app.gateway.app._ensure_admin_user", AsyncMock()),
            patch("deerflow.skills.projection.ensure_public_skill_projection"),
            patch("app.gateway.app.auth.close_oidc_service", AsyncMock()),
            patch("app.channels.service.start_channel_service", AsyncMock(return_value=fake_service)),
            patch("app.channels.service.get_channel_service", return_value=fake_service),
            patch("app.channels.service.stop_channel_service", AsyncMock()),
            patch("deerflow.persistence.engine.get_session_factory", return_value=MagicMock()),
            patch("app.scheduler.ScheduledTaskService", return_value=scheduled_service),
            patch("app.scheduler.notification_delivery.NotificationDeliveryWorker", return_value=worker_instance),
            patch("deerflow.persistence.run.RunRepository"),
        ):
            async with lifespan(app):
                assert getattr(app.state, "notification_delivery_worker", None) is None

    asyncio.run(run())

    # Startup survives, and nothing keeps enqueueing rows that no worker would send.
    scheduled_service.detach_notification_outbox.assert_called_once_with()
