"""Durable MCP tasks against real servers, in every kind of connection and form of the protocol."""

from __future__ import annotations

import json
import time
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from support.mcp_endpoint_stubs import EndpointStub
from support.stdio_mcp_server import command

from app.mcp_tasks import McpTaskService
from deerflow.config.database_config import DatabaseConfig
from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp.session_pool import get_session_pool, reset_session_pool
from deerflow.mcp.task_tool_caller import McpTaskToolCaller
from deerflow.mcp.tasks import ORDINARY_MCP_TASK_DRIVER, McpTaskDriverRegistry, OrdinaryMcpTaskDriver
from deerflow.mcp.tasks.ordinary import McpTaskProtocolError
from deerflow.mcp.tool_call import McpError
from deerflow.persistence.engine import close_engine, get_session_factory, init_engine_from_config
from deerflow.persistence.mcp_tasks import McpTaskRepository
from deerflow.persistence.mcp_tasks.model import McpTaskRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow

KINDS = ["stdio", "handshake", "stateless", "sse"]
REMOTE = KINDS[1:]
SCOPE = {"user_id": "user-1", "thread_id": "thread-1"}
ROLES = {"submit_tool": "submit_report", "status_tool": "status_report", "cancel_tool": "cancel_report"}
QUESTION = {"resultType": "input_required", "requestState": "state-1", "inputRequests": {"q": {"method": "elicitation/create", "params": {"mode": "form", "message": "Go on?", "requestedSchema": {"type": "object", "properties": {}}}}}}


@pytest_asyncio.fixture(autouse=True)
async def _closed(tmp_path, monkeypatch):
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    yield
    await get_session_pool().close_all()
    reset_session_pool()
    await close_engine()


@contextmanager
def _server(kind, folder, *, result=None, answer=None, delay=0.0, **settings):
    """One tool, ``status_report`` or ``cancel_report``; ``sent()`` is what it was called with."""
    tool = "cancel_report" if result and result["status"] == "cancelled" else "status_report"
    answer = answer or {"content": [], "structuredContent": result}
    if kind == "stdio":
        log = folder / "calls"
        definition = {"type": "stdio", **command(tools=[{"name": tool, "inputSchema": {"type": "object"}}], answer=answer, calls=str(log), delay=delay)}
        stub, sent = None, lambda: [json.loads(line)[1] for line in log.read_text().splitlines()]
        yield SimpleNamespace(config=_config(definition, settings), sent=sent, stub=stub)
        return
    with EndpointStub() as stub:
        stub.serves = "handshake" if kind == "sse" else kind
        stub.tool_name = tool

        def reply(_params):
            time.sleep(delay)
            return {"result": answer}

        stub.tool_answers[tool] = reply
        definition = {"type": "sse", "url": stub.url("/sse")} if kind == "sse" else {"type": "http", "url": stub.url("/mcp")}
        yield SimpleNamespace(config=_config(definition, settings), sent=lambda: [request["params"]["arguments"] for request in stub.requests_of("tools/call")], stub=stub)


def _config(definition, settings):
    return ExtensionsConfig.model_validate({"mcpServers": {"reports": {**definition, "task_toolsets": [{"name": "reports", **ROLES}], **settings}}})


def _call(config, tool="status_report", caller=None):
    return (caller or McpTaskToolCaller(config)).call_tool(server_name="reports", tool_name=tool, arguments={"task_id": "remote-1"}, **SCOPE)


async def _stored_task(tmp_path) -> McpTaskRepository:
    """A running task, as the releases with the former client stored it."""
    await init_engine_from_config(DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)))
    repo = McpTaskRepository(get_session_factory())
    now = datetime.now(UTC)
    row = {"id": "local-1", **SCOPE, "thread_incarnation": "incarnation-1", "server_name": "reports", "driver_name": "ordinary-tools", "remote_task_id": "remote-1", "task_name": "reports"}
    async with repo._sf() as session:
        session.add(ThreadMetaRow(**SCOPE, incarnation="incarnation-1", metadata_json={}, created_at=now, updated_at=now))
        session.add(McpTaskRow(**row, status="submitted", driver_data={**ROLES, "connection_scope": "deployment"}, next_poll_at=now - timedelta(seconds=5)))
        await session.commit()
    return repo


def _service(repo, config) -> McpTaskService:
    drivers = McpTaskDriverRegistry()
    drivers.register(ORDINARY_MCP_TASK_DRIVER, OrdinaryMcpTaskDriver(McpTaskToolCaller(config)))
    return McpTaskService(repository=repo, drivers=drivers, poll_interval_seconds=1, lease_seconds=120, max_concurrent_polls=8)


@pytest.mark.asyncio
@pytest.mark.no_auto_user
@pytest.mark.parametrize("status", ["running", "completed", "cancelled"])
@pytest.mark.parametrize("kind", KINDS)
async def test_a_stored_task_goes_on_after_the_upgrade(tmp_path, kind, status):
    repo = await _stored_task(tmp_path)
    stored = {**SCOPE, "thread_incarnation": "incarnation-1"}
    result = {"task_id": "remote-1", "status": status, **({"result": {"pages": 3}} if status == "completed" else {})}
    with _server(kind, tmp_path, result=result) as server:
        service = _service(repo, server.config)
        if status == "cancelled":
            await service.cancel_task(task_id="local-1", **stored)
        await service.run_once(now=datetime.now(UTC))

        task = await repo.get("local-1", **stored)
        assert task["last_poll_error"] is None and task["last_cancel_error"] is None
        assert (task["status"], task["result"]) == ("working" if status == "running" else status, result.get("result"))
        assert server.sent() == [{"task_id": "remote-1"}]


@pytest.mark.asyncio
@pytest.mark.no_auto_user
async def test_a_stored_task_waits_until_an_interceptor_loads_again(tmp_path):
    repo = await _stored_task(tmp_path)
    stored = {**SCOPE, "thread_incarnation": "incarnation-1"}
    with _server("http", tmp_path, result={"task_id": "remote-1", "status": "completed", "result": {"pages": 3}}) as server:
        faulty = server.config.model_copy(deep=True)
        faulty.model_extra["mcpInterceptors"] = ["a_module_that_is_not_there:build"]
        await _service(repo, faulty).run_once(now=datetime.now(UTC))
        task = await repo.get("local-1", **stored)
        assert task["status"] == "submitted" and "a_module_that_is_not_there:build" in task["last_poll_error"]
        assert server.stub.requests == []

        await _service(repo, server.config).run_once(now=datetime.now(UTC) + timedelta(minutes=10))
        task = await repo.get("local-1", **stored)
        assert (task["status"], task["result"]) == ("completed", {"pages": 3})


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", REMOTE)
async def test_a_task_declares_no_questions(tmp_path, kind):
    with _server(kind, tmp_path, result={"task_id": "remote-1", "status": "running"}) as server:
        await _call(server.config)
        requests = [json.loads(request.body) for request in server.stub.requests if request.method == "POST" and request.body]
        assert "elicitation" not in json.dumps(requests)
        [call] = server.stub.requests_of("tools/call")
        assert call["params"]["_meta"]["io.modelcontextprotocol/clientInfo"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", REMOTE)
async def test_a_question_ends_the_task_and_is_not_asked_again(tmp_path, kind):
    with _server(kind, tmp_path, answer=QUESTION) as server:
        with pytest.raises(McpTaskProtocolError, match="nobody can answer"):
            await _call(server.config)
        assert len(server.sent()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", REMOTE)
async def test_a_call_of_a_task_ends_at_its_time_limit(tmp_path, kind):
    # The time to connect is not the call's, and the other way round.
    with _server(kind, tmp_path, result={"task_id": "remote-1", "status": "running"}, delay=3, tool_call_timeout=0.4, session_init_timeout=30) as server:
        started = time.monotonic()
        with pytest.raises(TimeoutError) as failure:
            await _call(server.config)
        assert time.monotonic() - started < 2.5
        assert "initialization" not in str(failure.value)
        assert len(server.sent()) == 1


@pytest.mark.asyncio
async def test_the_tools_are_listed_once_after_a_restart_and_only_for_the_newer_form(tmp_path):
    result = {"task_id": "remote-1", "status": "running"}
    with _server("stateless", tmp_path, result=result) as server:
        # A copied argument needs the tool's description.
        server.stub.input_schema = {"type": "object", "properties": {"task_id": {"type": "string", "x-mcp-header": "Task"}}}
        caller = McpTaskToolCaller(server.config)
        for _ in range(3):
            assert (await _call(server.config, caller=caller)).structuredContent == result
        assert server.stub.header_values("Mcp-Param-Task") == ["remote-1"] * 3
        assert Counter(json.loads(request.body)["method"] for request in server.stub.requests if request.body) == {"server/discover": 1, "tools/list": 1, "tools/call": 3}
    with _server("handshake", tmp_path, result=result) as server:
        await _call(server.config)
        assert server.stub.requests_of("tools/list") == []


@pytest.mark.asyncio
async def test_a_refused_call_is_not_repeated_and_the_tools_are_listed_anew(tmp_path):
    with _server("stateless", tmp_path, result={"task_id": "remote-1", "status": "running"}) as server:
        caller = McpTaskToolCaller(server.config)
        answers = [{"error": {"code": -32602, "message": "Unknown field"}}]
        server.stub.tool_answers["status_report"] = lambda _params: answers.pop() if answers else {"result": {"content": [], "structuredContent": {"task_id": "remote-1", "status": "running"}}}
        with pytest.raises(McpError, match="Unknown field"):
            await _call(server.config, caller=caller)
        assert len(server.sent()) == 1
        await _call(server.config, caller=caller)
        assert len(server.stub.requests_of("tools/list")) == 2
