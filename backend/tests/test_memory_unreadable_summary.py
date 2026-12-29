"""``storage_class: markdown``: a damaged summary whose move aside is refused stays as it is.

While the file stays where it is, reading that memory is an error, never an empty summary.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from _router_auth_helpers import make_authed_test_app
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_account_export import _REAL_MEMORY_EXPORT_DOCUMENT, A_ID, MEMORY_UNREADABLE, PERSON_A, _archive, _Deployment, _memory_lines, _skipped

from app.gateway import account_export
from app.gateway.account_data import removal
from app.gateway.routers import memory as memory_router
from deerflow.agents.lead_agent.prompt import _get_memory_context
from deerflow.agents.memory import MemoryCorruptionError
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence.memory_items import MemoryItemRow

UNREADABLE = b'{"version": "2.0", "revision": 41, "user": {'
ITEMS = ("The ferry leaves from berth four", "Orchid orders close on Mondays")
NO_CHANGE = '{"user": {}, "history": {}, "newFacts": [], "factsToRemove": []}'
TURN = [HumanMessage(content="The ferry now leaves from berth seven.", id="h1"), AIMessage(content="Noted.", id="a1")]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(params=["read-only folder", "refused rename"])
def memory(request, tmp_path, monkeypatch):
    """One person's memory with items; ``break_summary`` damages the summary and refuses its move.

    A read-only folder is how this happens to an operator; it also stops the write
    that would follow. Refusing only the rename leaves that write possible.
    """
    config = {"storage_path": str(tmp_path / "memory"), "storage_class": "markdown", "token_counting": "char"}
    manager = DeerMem(backend_config=config)
    manager.create_fact(ITEMS[0], user_id=A_ID)
    manager.create_fact(ITEMS[1], user_id=A_ID, agent_name="analyst")
    manager._updater._llm = SimpleNamespace(invoke=lambda *args, **kwargs: AIMessage(content=NO_CHANGE))
    summary = next((tmp_path / "memory").rglob("memory.json"))

    def break_summary() -> None:
        summary.write_bytes(UNREADABLE)
        if request.param == "read-only folder":
            summary.parent.chmod(0o500)
            # Root would move the file all the same, and the test would prove nothing.
            assert os.geteuid() != 0, "Permission regressions require an unprivileged process"
            return
        replace = Path.replace

        def refuse(path, target):
            if path == summary and ".corrupt-" in Path(target).name:
                raise PermissionError("synthetic refusal")
            return replace(path, target)

        monkeypatch.setattr(Path, "replace", refuse)

    try:
        yield SimpleNamespace(manager=manager, config=config, summary=summary, break_summary=break_summary)
    finally:
        summary.parent.chmod(0o700)
        manager.close()


def _facts(memory) -> list[Path]:
    return sorted(memory.summary.parent.rglob("agents/*/facts/**/*.md"))


def _kept(memory) -> None:
    assert memory.summary.read_bytes() == UNREADABLE
    assert not list(memory.summary.parent.glob("memory.json.corrupt-*"))
    assert len(_facts(memory)) == 2


def _prompt(memory, monkeypatch, read_policy: str) -> str:
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: memory.manager)
    config = MemoryConfig(enabled=True, injection_enabled=True, backend_config={"failure_policy": {"read": read_policy}})
    return _get_memory_context(app_config=SimpleNamespace(memory=config), user_id=A_ID)


@pytest.mark.parametrize("read_policy", ["fail_open", "fail_closed"])
def test_a_run_goes_on_without_memory_or_fails_when_reads_must_succeed(memory, monkeypatch, read_policy) -> None:
    assert ITEMS[0] in _prompt(memory, monkeypatch, read_policy)
    memory.break_summary()

    if read_policy == "fail_closed":
        with pytest.raises(MemoryCorruptionError):
            _prompt(memory, monkeypatch, read_policy)
    else:
        assert _prompt(memory, monkeypatch, read_policy) == ""
    _kept(memory)


def test_routes_saving_and_clearing_fail_and_the_summary_stays(memory, monkeypatch) -> None:
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: memory.manager)
    monkeypatch.setattr(memory_router, "_resolve_memory_user_id", lambda request: A_ID)
    app = make_authed_test_app()
    app.include_router(memory_router.router)
    # A save from a conversation works while the summary does.
    assert memory.manager._updater.update_memory(TURN, thread_id="healthy", user_id=A_ID) is True

    with TestClient(app, raise_server_exceptions=False) as client:
        before = client.get("/api/memory")
        assert before.status_code == 200
        fact_id = before.json()["facts"][0]["id"]
        memory.break_summary()

        for read in ("/api/memory", "/api/memory?agent_name=analyst", "/api/memory/export", "/api/memory/status"):
            answer = client.get(read)
            assert (read, answer.status_code, answer.json()) == (read, 500, {"detail": "Stored memory data is corrupted."})
        writes = [
            client.post("/api/memory/reload"),
            client.post("/api/memory/facts", json={"content": "The ferry leaves from berth seven"}),
            client.patch(f"/api/memory/facts/{fact_id}", json={"content": "The ferry leaves from berth seven"}),
            client.delete(f"/api/memory/facts/{fact_id}"),
            client.post("/api/memory/import", json={"facts": []}),
            client.delete("/api/memory"),
        ]
        assert [answer.status_code for answer in writes] == [500] * len(writes)

    assert memory.manager._updater.update_memory(TURN, thread_id="broken", user_id=A_ID) is False
    with pytest.raises(MemoryCorruptionError):
        memory.manager.clear_memory(user_id=A_ID)
    _kept(memory)


@pytest.mark.anyio
async def test_the_memory_step_of_deleting_the_account_reports_a_refusal(memory, monkeypatch) -> None:
    memory.break_summary()
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: memory.manager)
    monkeypatch.setattr(removal, "get_memory_config", lambda: SimpleNamespace(backend_config=memory.config))

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(MemoryItemRow.__table__.create)
        found = await removal.Removal(None, async_sessionmaker(engine))._memory(SimpleNamespace(account_id=A_ID))
    finally:
        await engine.dispose()

    assert found == {"memory": 1, f"memory{removal.BECAUSE}the memory service refused to delete": 1}
    _kept(memory)


@pytest.mark.anyio
async def test_the_export_completes_and_lists_the_memory_as_left_out(memory, tmp_path, monkeypatch) -> None:
    deployment = _Deployment(tmp_path / "gateway", monkeypatch)
    monkeypatch.setattr(account_export, "memory_export_document", _REAL_MEMORY_EXPORT_DOCUMENT)
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: memory.manager)
    deployment.agents[A_ID] = [{"name": "analyst"}]
    await deployment.conversation(PERSON_A, "a-thread-1", "One", [("human", "hi")])
    await asyncio.to_thread(memory.break_summary)

    job = await deployment.export(PERSON_A)

    entries = _archive(job)
    assert any(name.endswith("transcript.md") for name in entries)
    assert not [name for name in entries if name.endswith("memory.json")]
    assert _skipped(job) == {"memory.json": "unreadable", "agents/analyst/memory.json": "unreadable"}
    assert _memory_lines(entries) == [MEMORY_UNREADABLE, "- memory.json: it could not be read"]
    _kept(memory)
