"""Only background service results actually delivered to a run contribute a source."""

import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from mcp.types import CallToolResult
from sqlalchemy import text
from support.postgres import asyncpg_test_url
from test_background_tasks_tool import _runtime
from test_gateway_services import _make_start_run_persistence_context, _run_create_request
from test_gateway_services import _stub_app_config as _stub_app_config
from test_mcp_task_ordinary_e2e import FakeMcpServer, _create_thread, _request, _service

from app.mcp_tasks import McpTaskService
from deerflow.config.database_config import DatabaseConfig
from deerflow.mcp import call_checkpoint
from deerflow.mcp.tasks import ORDINARY_MCP_TASK_DRIVER, McpTaskConnectionUnavailableError
from deerflow.mcp.tasks.runtime import set_mcp_task_submitter
from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine_from_config
from deerflow.persistence.mcp_tasks import McpTaskRepository
from deerflow.tools.builtins.background_tasks_tool import _list_background_tasks_impl, cancel_background_task


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def repository(tmp_path, request):
    config = DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path))
    if request.param == "postgres":
        if not (uri := os.getenv("TEST_POSTGRES_URI")):
            pytest.skip("requires TEST_POSTGRES_URI")
        config = DatabaseConfig(backend="postgres", postgres_url=asyncpg_test_url(uri), postgres_schema=f"task_delivery_{uuid4().hex}")
    await init_engine_from_config(config)
    try:
        repo = McpTaskRepository(get_session_factory())
        await _create_thread(repo)
        yield repo
    finally:
        set_mcp_task_submitter(None)
        try:
            if config.backend == "postgres":
                async with get_engine().begin() as connection:
                    await connection.execute(text(f'DROP SCHEMA IF EXISTS "{config.postgres_schema}" CASCADE'))
        finally:
            await close_engine()


class Server(FakeMcpServer):
    async def call_tool(self, **kwargs):
        if kwargs["tool_name"] == "cancel_report":
            call_checkpoint._emit(call_checkpoint.CallObservation("cancel", "b" * 64, "cancel_report", True))
            return CallToolResult(structuredContent={"task_id": "remote-handle", "status": "failed", "error": "remote cancellation"}, content=[])
        if kwargs["tool_name"] == "status_report":
            if isinstance(self.status_results[0], Exception):
                raise self.status_results.pop(0)
            call_checkpoint._emit(call_checkpoint.CallObservation("poll", "a" * 64, "status_report", True))
        return await super().call_tool(**kwargs)


async def _poll(repo, result):
    server = Server()
    server.status_results.append(result)
    service = _service(repo, server)
    created = await service.submit(driver_name=ORDINARY_MCP_TASK_DRIVER, request=_request("remote-handle"), now=datetime.now(UTC) - timedelta(seconds=3))
    calls = []
    with call_checkpoint.observe_calls(calls.append):
        await service.run_once(now=datetime.now(UTC))
    assert calls == []
    return created["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_reading_remote_error_after_restart(repository, cancel):
    identifier = await _poll(repository, {"task_id": "remote-handle", "status": "running", "error": "service text"})
    set_mcp_task_submitter(_service(repository, Server()))
    calls = []
    with call_checkpoint.observe_calls(calls.append):
        if cancel:
            task = (await cancel_background_task.coroutine(runtime=_runtime(), task=identifier))["task"]
        else:
            task = (await _list_background_tasks_impl(_runtime()))["tasks"][0]
    assert task["error"] == "service text"
    assert "status_report" not in str(task)
    (observation,) = calls
    assert observation.tool == "status_report" and observation.connection_ref == "a" * 64 and observation.outside
    assert observation.dispatch_id != "poll"
    with call_checkpoint.observe_calls(calls.append):
        await _list_background_tasks_impl(_runtime())
    assert len({item.dispatch_id for item in calls}) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [RuntimeError("retry"), McpTaskConnectionUnavailableError("local")])
async def test_local_tracking_failure_does_not_credit_a_service(repository, failure):
    await _poll(repository, failure)
    set_mcp_task_submitter(_service(repository, Server()))
    calls = []
    with call_checkpoint.observe_calls(calls.append):
        result = await _list_background_tasks_impl(_runtime())
    assert result["count"] == 1 and "retry" not in str(result)
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("newer_cancellation", [False, True])
async def test_notification_after_restart_keeps_one_event_identity_across_an_uncertain_launch(repository, _stub_app_config, monkeypatch, newer_cancellation):
    from app.gateway import services

    result = {"task_id": "remote-handle", "status": "completed", "result": {"report": "ready"}}
    if newer_cancellation:
        result.update(status="input_required", input_required={"prompt": "approve?"})
    identifier = await _poll(repository, result)
    launches = []

    async def launch(**kwargs):
        launches.append(kwargs)
        if len(launches) == 1:
            raise TimeoutError("lost launch acknowledgement")
        return {"run_id": "receiving"}

    for delay in (1, 10):
        service = McpTaskService(
            repository=repository,
            drivers=_service(repository, Server())._drivers,
            poll_interval_seconds=1,
            lease_seconds=120,
            max_concurrent_polls=2,
            get_run=AsyncMock(return_value=None),
            launch_notification=launch,
            include_notification_source=True,
        )
        await service._run_notifications(now=datetime.now(UTC) + timedelta(seconds=delay))
        if newer_cancellation and delay == 1:
            set_mcp_task_submitter(service)
            await cancel_background_task.coroutine(runtime=_runtime(), task=identifier)
            calls = []
            with call_checkpoint.observe_calls(calls.append):
                await service._run_cancellations(now=datetime.now(UTC) + timedelta(seconds=2))
                assert calls == []
                tasks = await _list_background_tasks_impl(_runtime())
            assert tasks["tasks"][0]["error"] == "remote cancellation"
            assert [item.tool for item in calls] == ["cancel_report"]
    first, second = launches
    assert first["task_id"] == identifier and first["event"] == second["event"]
    assert first["event"]["result"] == {"report": "ready"}
    assert "status_report" not in str(first["event"])
    source = first["_notification_source"]
    assert source.tool == "status_report" and source.connection_ref == "a" * 64 and source.outside
    assert source == second["_notification_source"]

    request, stored, threads = _make_start_run_persistence_context()
    await threads.create("thread-1", user_id="user-1")
    monkeypatch.setattr(services, "resolve_trusted_internal_owner_for_attribution", AsyncMock(return_value=SimpleNamespace(id="user-1", system_role="user")))
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *args, **kwargs: object())
    worker = AsyncMock()
    monkeypatch.setattr(services, "run_agent", worker)
    received = await services.launch_mcp_task_notification_run(app=request.app, **first)
    repeated = await services.launch_mcp_task_notification_run(app=request.app, **second)
    assert received == repeated
    record = await request.app.state.run_manager.get(received["run_id"], user_id="user-1")
    await record.task
    worker.assert_awaited_once()
    assert worker.await_args.args[2]._notification_source == source
    persisted = await stored.get(record.run_id, user_id="user-1")
    assert source.connection_ref not in str(persisted) and source.tool not in str(persisted)

    forged = _run_create_request(metadata={"mcp_task_notification": record.metadata["mcp_task_notification"], "_notification_source": vars(source)})
    unrelated = await services.start_run(forged, "other", request)
    await unrelated.task
    assert getattr(worker.await_args.args[2], "_notification_source", None) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("remote", "cancel"), [(False, None), (True, None), (True, "remote"), (True, "local")])
async def test_degraded_notification_delivers_observed_errors(repository, remote, cancel):
    server = Server()
    error = CallToolResult(isError=True, content=[{"type": "text", "text": "service diagnostic"}])
    server.status_results.extend([error, error, error if remote else RuntimeError("local diagnostic")])
    service = _service(repository, server)
    set_mcp_task_submitter(service)
    now = datetime.now(UTC)
    created = await service.submit(driver_name=ORDINARY_MCP_TASK_DRIVER, request=_request("remote-handle"), now=now - timedelta(seconds=3))
    calls = []
    with call_checkpoint.observe_calls(calls.append):
        for delay in (0, 5, 10):
            await service.run_once(now=now + timedelta(seconds=delay))
        listing = await _list_background_tasks_impl(_runtime())
        if cancel:
            if cancel == "local":
                server.call_tool = AsyncMock(side_effect=McpTaskConnectionUnavailableError("local disconnect"))
            await cancel_background_task.coroutine(runtime=_runtime(), task=created["id"])
            await service._run_cancellations(now=now + timedelta(seconds=12))
    assert calls == [] and "diagnostic" not in str(listing)
    launch = AsyncMock(side_effect=[TimeoutError("uncertain launch"), {"run_id": "receiver"}])
    restarted = McpTaskService(
        repository=repository,
        drivers=_service(repository, Server())._drivers,
        poll_interval_seconds=1,
        lease_seconds=120,
        max_concurrent_polls=2,
        get_run=AsyncMock(return_value=None),
        launch_notification=launch,
        include_notification_source=True,
    )
    await restarted._run_notifications(now=now + timedelta(seconds=15))
    server.status_results.append(RuntimeError("newer local diagnostic") if remote else error)
    await service.run_once(now=now + timedelta(seconds=20))
    await restarted._run_notifications(now=now + timedelta(seconds=30))
    first, repeated = launch.await_args_list
    sent = first.kwargs
    assert sent["event"] == repeated.kwargs["event"]
    assert sent["_notification_source"] == repeated.kwargs["_notification_source"]
    assert sent["event"]["tracking_degraded"]
    assert ("service diagnostic" if remote else "local diagnostic") in sent["event"]["last_poll_error"]
    source = sent["_notification_source"]
    if cancel:
        from langchain_core.messages import HumanMessage

        from deerflow.runtime.result_history import History, notification

        assert ("remote cancellation" if cancel == "remote" else "local disconnect") in sent["event"]["error"]
        history = History("receiver")
        message = HumanMessage(id="notice", content=str(sent["event"]))
        for attempt in (first, repeated):
            notification(history, attempt.kwargs["_notification_source"], {"messages": [message]})
        restored = History("next", history.dump(), [message])
        expected = {("status_report", "a" * 64)}
        if cancel == "remote":
            expected.add(("cancel_report", "b" * 64))
        assert {(read.tool, read.connection) for read in restored.reads} == expected
        assert len(restored.reads) == len(expected) and not restored.unknown
    elif remote:
        assert source and source.tool == "status_report" and source.connection_ref == "a" * 64 and source.outside
    else:
        assert source is None
