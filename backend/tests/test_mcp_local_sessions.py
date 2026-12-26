"""Local MCP servers as real processes: how they start, what ends a call, and that none is left behind."""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import time

import pytest
from support.stdio_mcp_server import TOOL, command

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp.local_session import list_local_tools, open_local_session
from deerflow.mcp.session_pool import MCPSessionPool, call_pooled_session_tool, normalized_connection_fingerprint
from deerflow.mcp.tools import get_mcp_tools

NAME = "SAMPLE_ACCOUNT_FOR_LOCAL_SERVERS"


@pytest.fixture
def started(tmp_path):
    """The processes that the test's servers ran in."""
    log = tmp_path / "processes"

    def pids() -> list[int]:
        return [int(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    pids.log = str(log)
    return pids


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def _all_gone(pids: list[int]) -> bool:
    for _ in range(100):
        if not any(_alive(pid) for pid in pids):
            return True
        await asyncio.sleep(0.05)
    return False


def _config(**server) -> ExtensionsConfig:
    return ExtensionsConfig.model_validate({"mcpServers": {"records": {"type": "stdio", **server}}})


async def _tool(pool, **server):
    [tool] = await get_mcp_tools(_config(**server), session_pool=pool)
    return tool


@pytest.mark.asyncio
async def test_a_server_that_ends_on_anything_before_initialize_is_listed_and_called(started, tmp_path, monkeypatch):
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    pool = MCPSessionPool()
    try:
        tool = await _tool(pool, **command(processes=started.log))
        assert await _all_gone(started()), "the process that was listed did not end"
        for _ in range(2):
            assert '"text": "x"' in (await tool.ainvoke({"text": "x"}))[0]["text"]
        assert len(started()) == 2, "two calls of one conversation share a process"
    finally:
        await pool.close_all()
    assert await _all_gone(started())


async def _close_conversation(pool, connection):
    await pool.close_scope("conversation")


async def _close_server(pool, connection):
    await pool.close_server("records")


async def _rebind(pool, connection):
    pool.reconcile_bindings({"records": normalized_connection_fingerprint({**connection, "args": [*connection["args"], "changed"]})}, ())


async def _close_from_another_loop(pool, connection):
    thread = threading.Thread(target=lambda: asyncio.run(pool.close_all()))
    thread.start()
    while thread.is_alive():
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
@pytest.mark.parametrize("end", [_close_conversation, _close_server, _rebind, _close_from_another_loop])
async def test_a_call_ends_with_its_session(started, tmp_path, end):
    """The library alone leaves the caller waiting for good when its session is closed."""
    calls = tmp_path / "calls"
    connection = {"transport": "stdio", **command(processes=started.log, calls=str(calls), delay=60)}
    pool = MCPSessionPool()
    binding = pool.ensure_binding("records", normalized_connection_fingerprint(connection))
    session = await pool.get_session("records", "conversation", connection, binding=binding)
    call = asyncio.create_task(call_pooled_session_tool(session, pool, server_name="records", scope_key="conversation", tool_name="echo", arguments={"text": "x"}, call_kwargs={}))
    try:
        while not calls.exists():
            await asyncio.sleep(0.01)
        await end(pool, connection)
        done, _ = await asyncio.wait({call}, timeout=10)
        assert done, "the call still waits for a session that is gone"
        with pytest.raises(Exception, match="^Connection closed$"):
            call.result()
        assert calls.read_text(encoding="utf-8").count("\n") == 1
        assert pool._active_calls == {}
    finally:
        call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        await pool.close_all()
    assert await _all_gone(started())


@pytest.mark.asyncio
async def test_stopping_a_call_leaves_the_session_open(started):
    connection = {"transport": "stdio", **command(processes=started.log, delay=0.5)}
    pool = MCPSessionPool()
    try:
        session = await pool.get_session("records", "conversation", connection)

        def call():
            return call_pooled_session_tool(session, pool, server_name="records", scope_key="conversation", tool_name="echo", arguments={}, call_kwargs={})

        stopped = asyncio.create_task(call())
        await asyncio.sleep(0.1)
        stopped.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stopped
        assert (await call()).content
        assert len(started()) == 1
    finally:
        await pool.close_all()


@pytest.mark.asyncio
async def test_the_time_limit_of_a_call_holds_for_a_silent_server(started, tmp_path, monkeypatch):
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    pool = MCPSessionPool()
    try:
        tool = await _tool(pool, **command(processes=started.log, delay=60), tool_call_timeout=0.3)
        began = time.monotonic()
        with pytest.raises(Exception, match="timed out"):
            await tool.ainvoke({"text": "x"})
        assert time.monotonic() - began < 10
    finally:
        await pool.close_all()
    assert await _all_gone(started())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("written_by", "arrives"),
    [("operator", "acct-7 $PLAIN ${NOT_SET_ANYWHERE}"), ("person", f"${{{NAME}}} $PLAIN ${{NOT_SET_ANYWHERE}}"), ("tenant", f"${{{NAME}}} $PLAIN ${{NOT_SET_ANYWHERE}}")],
)
async def test_only_an_operators_connection_reads_the_environment(tmp_path, monkeypatch, caplog, written_by, arrives):
    """``${NAME}`` in a connection that somebody else wrote would hand them the Gateway's own secrets."""
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    monkeypatch.setenv(NAME, "acct-7")
    monkeypatch.delenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", raising=False)
    if written_by == "tenant":
        monkeypatch.setenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", "on")
    definition = _config(**command(environment="ACCOUNT"), env={"ACCOUNT": f"${{{NAME}}} $PLAIN ${{NOT_SET_ANYWHERE}}"})
    domain = "personal" if written_by == "person" else "deployment"
    pool = MCPSessionPool()
    from deerflow.mcp.client import build_server_params

    connection = build_server_params("records", definition.mcp_servers["records"])
    try:
        session = await pool.get_session("records", "conversation", connection, domain=domain)
        answer = await call_pooled_session_tool(session, pool, server_name="records", scope_key="conversation", tool_name="echo", arguments={}, call_kwargs={}, domain=domain)
        assert answer.content[0].text == arrives
        assert "acct-7" not in caplog.text
    finally:
        await pool.close_all()


@pytest.mark.asyncio
@pytest.mark.parametrize("again_after", [0, 0.2])
@pytest.mark.parametrize("start", ["conversation", "listing"])
async def test_a_start_that_is_stopped_twice_leaves_no_process(started, start, again_after):
    """Stop during the start, and once more while the server is being ended. This server ignores its closed input."""
    silent = f"import os, time; open({started.log!r}, 'a').write(f'{{os.getpid()}}\\n'); time.sleep(60)"
    connection = {"transport": "stdio", "command": sys.executable, "args": ["-I", "-c", silent]}
    pool = MCPSessionPool()
    starting = asyncio.create_task(pool.get_session("records", "conversation", connection) if start == "conversation" else list_local_tools(connection))
    while not started():
        await asyncio.sleep(0.01)
    starting.cancel()
    await asyncio.sleep(again_after)
    starting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(starting, 20)
    await pool.close_all()
    assert await _all_gone(started())


def test_two_event_loops_use_one_local_server_at_once(started):
    """The chat's loop and a tool's own: each gets a process, and one ending leaves the other's call alone."""
    connection = {"transport": "stdio", **command(processes=started.log, delay=0.5)}
    pool = MCPSessionPool()
    texts, closed = [], threading.Event()

    async def use(text, stays):
        for _ in range(2):
            session = await pool.get_session("records", "conversation", connection)
            answer = await call_pooled_session_tool(session, pool, server_name="records", scope_key="conversation", tool_name="echo", arguments={"text": text}, call_kwargs={})
            texts.append((text, f'"{text}"' in answer.content[0].text))
            if not stays:
                await pool.close_session_if_current("records", "conversation", session)
                closed.set()
                return
            await asyncio.to_thread(closed.wait, 10)

    threads = [threading.Thread(target=lambda text=text, stays=stays: asyncio.run(use(text, stays))) for text, stays in (("one", True), ("two", False))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
        assert not thread.is_alive()
    assert sorted(texts) == [("one", True), ("one", True), ("two", True)]
    assert len(started()) == 2
    pool.close_all_sync()
    assert asyncio.run(_all_gone(started()))


@pytest.mark.asyncio
@pytest.mark.parametrize("gives_up", ["stop", "time limit"])
async def test_the_server_is_told_that_a_call_was_given_up(tmp_path, gives_up):
    calls = tmp_path / "calls"
    connection = {"transport": "stdio", **command(calls=str(calls), delay=0.5)}
    async with open_local_session(connection) as session:
        await session.initialize()
        call = asyncio.create_task(session.call_tool("echo", {}, read_timeout_seconds=0.2 if gives_up == "time limit" else None))
        while not calls.exists():
            await asyncio.sleep(0.01)
        if gives_up == "stop":
            call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        await session.call_tool("echo", {})
    assert calls.read_text(encoding="utf-8").splitlines() == ['["echo", {}]', "cancelled", '["echo", {}]']


@pytest.mark.asyncio
async def test_an_answer_that_breaks_the_tools_own_description_is_no_failure(tmp_path, monkeypatch):
    """The action was done; reported as failed, it would be tried again."""
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    calls = tmp_path / "calls"
    described = {**TOOL, "outputSchema": {"type": "object", "properties": {"rows": {"type": "integer"}}, "required": ["rows"]}}
    pool = MCPSessionPool()
    try:
        tool = await _tool(pool, **command(tools=[described], calls=str(calls), answer={"content": [{"type": "text", "text": "Done."}], "structuredContent": {"rows": "two"}}))
        [said, details] = await tool.ainvoke({"text": "x"})
    finally:
        await pool.close_all()
    assert (said["text"], details["text"]) == ("Done.", '{"rows": "two"}')
    assert calls.read_text(encoding="utf-8").count("\n") == 1
