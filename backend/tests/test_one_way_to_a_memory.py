"""Everybody gets a memory through one place, and gets the one they always got.

A small print shop: Alice owns the synth "analyst", which Bob works with too. The tables say
for each use of a memory what happens on the way to it: who is asked, on which thread or loop,
and last how many statements the database gets.
"""

import ast
import asyncio
import inspect
import json
import re
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import event, select
from test_agent_conversation_http import app_for
from test_agent_instance_memory import setup_memory
from test_agent_instances import create
from test_agent_instances import instances as instances

from app.gateway import account_export
from app.gateway.account_data import removal
from app.gateway.message_times import stamp_accepted
from app.gateway.routers import agents as agent_routes
from app.gateway.routers import memory as memory_routes
from deerflow.agent_instances import memory as instance_memory
from deerflow.agent_instances import memory_search, owner_gate
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agent_instances.memory import InstanceMemory, SqlMemoryStorage
from deerflow.agents.lead_agent.prompt import _get_memory_context
from deerflow.agents.memory import manager as manager_module
from deerflow.agents.memory import reach, tools
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryStorageCorruption
from deerflow.agents.memory.backends.noop.noop_manager import NoopMemoryManager
from deerflow.agents.memory.item_storage import ItemStorage
from deerflow.agents.memory.manager import InstanceMemoryName, PersonMemoryName, memory_execution_scope
from deerflow.agents.memory.summarization_hook import memory_flush_hook
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.agents.middlewares.summarization_middleware import DeerFlowSummarizationMiddleware
from deerflow.client import DeerFlowClient
from deerflow.config import app_config, memory_config
from deerflow.config.app_config import AppConfig
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence import engine
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentMemoryRow
from deerflow.persistence.base import Base
from deerflow.persistence.memory_clearings import MemoryState
from deerflow.persistence.memory_items import MemoryItemRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import reset_current_user, set_current_user
from deerflow.utils.file_io import run_file_io

CALLS = (
    "add",
    "add_nowait",
    "get_context",
    "search",
    "search_memories",
    "get_memory",
    "reload_memory",
    "create_fact",
    "update_fact",
    "delete_fact",
    "clear_memory",
    "import_memory",
    "cancel_by_agent",
    "add_item",
    "change_item",
    "remove_item",
    "read_item",
)
THREADS = {"MainThread": "loop", "asyncio": "default pool", "file-io": "file pool", "instance-memory": "synth pool", "memory-search": "search pool"}


def where():
    name = threading.current_thread().name
    return next((kind for prefix, kind in THREADS.items() if name.startswith(prefix)), name)


class Shop:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp_path, self.monkeypatch, self.steps, self.statements, self._inside = tmp_path, monkeypatch, [], 0, threading.local()

    @classmethod
    async def open(cls, instances, tmp_path, monkeypatch):
        self = cls(tmp_path, monkeypatch)
        self.agents, self.authority, threads, self.sf, memory = await setup_memory(instances)
        self.agents.memory_service = memory
        async with self.sf.kw["bind"].begin() as connection:
            await connection.run_sync(Base.metadata.create_all, tables=[Base.metadata.tables[name] for name in ("memory_clearings", "memory_clearings_pending")])
        async with self.sf() as session, session.begin():
            session.add_all([UserRow(id="alice", email="alice@example.com"), UserRow(id="bob", email="bob@example.com")])
        self.synth = await create(self.agents, custody="company", shared_with=BOB)
        self.app = app_for(self.agents, self.authority, threads, monkeypatch, actor=ALICE, permissions=["agents:read", "agents:write", "memory:read", "memory:write"])
        self.settle()
        self.loop = asyncio.get_running_loop()
        monkeypatch.setattr(engine, "_session_factory", self.sf)
        monkeypatch.setattr(engine, "_engine_loop", self.loop)
        self.fact = (await asyncio.to_thread(self.base.create_fact, "Paper comes on Monday", user_id="alice"))[1]
        self.watch()
        return self

    def settle(self):
        """The settings, and the installation's own backend in the place where the product keeps it."""
        backend_config = {"storage_path": str(self.tmp_path / "private"), "token_counting": "char", "debounce_seconds": 300}
        config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "memory": {"backend_config": backend_config}})
        for module, name, value in (
            (app_config, "_app_config", config),
            (app_config, "_app_config_is_custom", True),
            (memory_config, "_memory_config", config.memory),
            (memory_search, "get_agents_api_config", lambda: SimpleNamespace(enabled=True)),
        ):
            self.monkeypatch.setattr(module, name, value)
        self.base = DeerMem(backend_config=backend_config)
        self.monkeypatch.setattr(manager_module, "_memory_manager", self.base)
        self.monkeypatch.setattr(manager_module, "_memory_judge_signature", manager_module._judging_config_signature(config.memory))

    def watch(self):
        """Write down each step on the way to a memory, whoever takes it."""
        # Every look for the installation's backend passes here.
        self._note(manager_module, "_refresh_judge_for_reloaded_config", lambda *_a, **_k: "backend")
        self._note(owner_gate, "require_owner", lambda *_a, **_k: "owner?")
        self._note(memory_search, "require_owner", lambda *_a, **_k: "owner?")
        self._note(instance_memory, "execution_memory_enabled", lambda *_a, **_k: "allowed?")
        self._note(InstanceMemory, "bind", lambda *_a, execution=None, management_write=False, **_k: f"bind {'run' if execution else 'owner'}{' to write' if management_write else ''}")
        self._note(InstanceMemory, "_admitted", lambda *_a, write, check_epoch=True, **_k: f"admit {'read' if not write else 'write' if check_epoch else 'write in any epoch'}")
        for name in CALLS:
            self._watch_call(name)
        # What a compaction hands over is worked on at once, beside the steps that are counted here.
        self.monkeypatch.setattr("deerflow.agents.memory.backends.deermem.deermem.core.queue.threading.Timer", MagicMock())
        event.listen(self.sf.kw["bind"].sync_engine, "before_cursor_execute", self._count)

    def _count(self, *_args):
        self.statements += 1

    def _note(self, owner, name, say):
        original = getattr(owner, name)

        def noted(*args, **kwargs):
            self.steps.append(f"{say(*args, **kwargs)} @ {where()}")
            return original(*args, **kwargs)

        self.monkeypatch.setattr(owner, name, noted)

    def _watch_call(self, name):
        original = getattr(DeerMem, name)

        def called(manager, *args, **kwargs):
            if not getattr(self._inside, "call", False):
                whose = "person" if manager is self.base else "synth of a run" if manager._synth else "synth"
                scope = inspect.signature(original).bind(manager, *args, **kwargs).arguments
                self.steps.append(f"{whose}.{name}({scope.get('user_id')}, {scope.get('agent_name')}) @ {where()}")
            before, self._inside.call = getattr(self._inside, "call", False), True
            try:
                return original(manager, *args, **kwargs)
            finally:
                self._inside.call = before

        self.monkeypatch.setattr(DeerMem, name, called)

    # ── The callers ──────────────────────────────────────────────────────

    def person_run(self, agent_name=None):
        return SimpleNamespace(context={"thread_id": "desk", "user_id": "alice", **({"agent_name": agent_name} if agent_name else {})})

    async def synth_run(self):
        chat = await self.authority.create(actor=BOB, instance_id=self.synth.id, creation_id=operation())
        execution = await self.authority.execution(actor=BOB, thread_id=chat["thread_id"])
        return SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: execution, "thread_id": chat["thread_id"], "user_id": "bob"})

    async def prompt(self, runtime, agent_name=None):
        with memory_execution_scope(runtime.context.get(AGENT_EXECUTION_CONTEXT_KEY)):
            await asyncio.to_thread(_get_memory_context, agent_name, app_config=app_config.get_app_config(), user_id=runtime.context["user_id"])

    async def tool(self, runtime, tool, *args):
        with memory_execution_scope(runtime.context.get(AGENT_EXECUTION_CONTEXT_KEY)):
            await asyncio.to_thread(tool.func, runtime, *args)

    def messages(self):
        [question] = stamp_accepted({"messages": [HumanMessage(content="Ink comes on Tuesday", id="q")]}, "2026-01-05T08:00:00+00:00")["messages"]
        return [question, AIMessage(content="Noted.", id="a"), HumanMessage(content="Thanks", id="q2"), AIMessage(content="Fine.", id="a2")]

    async def end(self, runtime, agent_name=None):
        await MemoryMiddleware(agent_name=agent_name).aafter_agent({"messages": self.messages()}, runtime)

    async def end_sync(self, runtime, agent_name=None):
        await asyncio.to_thread(MemoryMiddleware(agent_name=agent_name).after_agent, {"messages": self.messages()}, runtime)

    async def compact(self, runtime, way="acompact_state"):
        async def answer(*_args, **_kwargs):
            return SimpleNamespace(text="A short summary.")

        model = SimpleNamespace(ainvoke=answer, invoke=lambda *_a, **_k: SimpleNamespace(text="A short summary."))
        model.with_config = lambda **_kwargs: model
        middleware = DeerFlowSummarizationMiddleware(model=model, trigger=("messages", 2), keep=("messages", 1), token_counter=len, before_summarization=[memory_flush_hook])
        call = getattr(middleware, way)
        state = {"messages": self.messages()}
        assert await (call(state, runtime, force=True) if way == "acompact_state" else asyncio.to_thread(call, state, runtime, force=True)) is not None

    async def route(self, name, *args, **kwargs):
        token = set_current_user(SimpleNamespace(id="alice"))
        try:
            return await inspect.unwrap(getattr(memory_routes, name))(*args, SimpleNamespace(state=SimpleNamespace(), headers={}), **kwargs)
        finally:
            reset_current_user(token)

    async def synth_route(self, method, path="", **options):
        response = await self.ask_synth(method, path, **options)
        assert response.is_success, response.text

    async def ask_synth(self, method, path="", **options):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
            return await client.request(method, f"/api/agent-instances/{self.synth.id}/memory{path}", **options)

    async def client(self, call, *args, agent_name=None):
        client = DeerFlowClient.__new__(DeerFlowClient)
        client._agent_name = agent_name
        token = set_current_user(SimpleNamespace(id="alice"))
        try:
            await asyncio.to_thread(getattr(client, call), *args)
        finally:
            reset_current_user(token)

    async def search(self, *names):
        await memory_search.search_memories(self.agents, "paper", names, actor=ALICE)


@pytest_asyncio.fixture
async def shop(instances, tmp_path, monkeypatch):
    return await Shop.open(instances, tmp_path, monkeypatch)


def for_persons(shop):
    """Each use of a person's memory, by whom."""
    run, printer = shop.person_run(), shop.person_run("printer")
    fact, imported = memory_routes.FactCreateRequest(content="Ink comes on Tuesday"), memory_routes.MemoryImportRequest(**IMPORTED)
    return {
        "prompt": lambda: shop.prompt(run),
        "prompt of an agent": lambda: shop.prompt(printer, "printer"),
        "end of a run": lambda: shop.end(run),
        "end of an agent's run": lambda: shop.end(printer, "printer"),
        "end of a run off the loop": lambda: shop.end_sync(run),
        "compaction": lambda: shop.compact(run),
        "compaction off the loop": lambda: shop.compact(run, "compact_state"),
        "tool search": lambda: shop.tool(run, tools.memory_search_tool, "paper"),
        "tool get": lambda: shop.tool(printer, tools.memory_get_tool, "none"),
        "tool add": lambda: shop.tool(run, tools.memory_add_tool, "Glue is in the cellar"),
        "tool update": lambda: shop.tool(run, tools.memory_update_tool, shop.fact, "Paper comes on Sunday"),
        "tool delete": lambda: shop.tool(run, tools.memory_delete_tool, "none"),
        "route get": lambda: shop.route("get_memory"),
        "route reload": lambda: shop.route("reload_memory"),
        "route status": lambda: shop.route("get_memory_status"),
        "route export": lambda: shop.route("export_memory", agent_name="printer"),
        "route create": lambda: shop.route("create_memory_fact_endpoint", fact),
        "route change": lambda: shop.route("update_memory_fact_endpoint", shop.fact, memory_routes.FactPatchRequest(content="Paper comes daily")),
        "route delete": lambda: shop.route("delete_memory_fact_endpoint", shop.fact),
        "route import": lambda: shop.route("import_memory", imported),
        "download of all data": lambda: account_export.memory_export_document("alice"),
        "download, an agent's part": lambda: account_export.memory_export_document("alice", agent_name="printer"),
        "search of several": lambda: shop.search(PersonMemoryName("alice")),
        "route clear": lambda: shop.route("clear_memory"),
        "removal of the account": lambda: run_file_io(removal._forget_memory, "alice"),
    }


def for_the_backend_itself(shop):
    """What goes on asking for the backend without the one place."""
    return {
        "deletion of an agent": lambda: asyncio.to_thread(agent_routes._cancel_pending_memory_for_agent, "printer", "alice"),
        "embedded client, get": lambda: shop.client("get_memory"),
        "embedded client, import": lambda: shop.client("import_memory", IMPORTED),
        "embedded client, clear": lambda: shop.client("clear_memory", agent_name="printer"),
    }


def for_owners(shop):
    """Each use of a synth's memory by its owner."""
    return {
        "get": lambda: shop.synth_route("GET"),
        "export": lambda: shop.synth_route("GET", "/export"),
        "create": lambda: shop.synth_route("POST", "/facts", json={"content": "Toner is in the cellar"}),
        "import": lambda: shop.synth_route("POST", "/import", json={"document": {"facts": []}}),
        "clear": lambda: shop.synth_route("DELETE"),
        "search of several": lambda: shop.search(PersonMemoryName("alice"), InstanceMemoryName(shop.synth.id)),
    }


def for_runs(shop):
    """Each use of a synth's memory in a run of somebody it is shared with."""
    return {
        "prompt": shop.prompt,
        "end of a run": lambda run: shop.end(run, "analyst"),
        "end of a run off the loop": lambda run: shop.end_sync(run, "analyst"),
        "compaction": shop.compact,
        "compaction off the loop": lambda run: shop.compact(run, "compact_state"),
        "tool search": lambda run: shop.tool(run, tools.memory_search_tool, "toner"),
        "tool get": lambda run: shop.tool(run, tools.memory_get_tool, "none"),
        "tool add": lambda run: shop.tool(run, tools.memory_add_tool, "Toner is in the cellar"),
    }


async def seen(shop, use, *args):
    shop.steps.clear()
    shop.statements = 0
    await use(*args)
    return [*shop.steps, shop.statements]


async def seen_in_runs(shop):
    """The first and the second use in one run: only the first binds the memory."""
    found = {}
    for name, use in for_runs(shop).items():
        run = await shop.synth_run()
        found[name] = [await seen(shop, use, run), await seen(shop, use, run)]
    return found


sqlite = pytest.mark.parametrize("instances", ["sqlite"], indirect=True)
IMPORTED = {"facts": [{"id": "f1", "content": "Glue comes on Friday", "category": "context", "confidence": 0.9}]}

PERSONS = {
    "prompt": ["backend @ default pool", "person.get_context(alice, None) @ default pool", 0],
    "prompt of an agent": ["backend @ default pool", "person.get_context(alice, printer) @ default pool", 0],
    "end of a run": ["backend @ default pool", "person.add(alice, None) @ loop", 1],
    "end of an agent's run": ["backend @ default pool", "person.add(alice, printer) @ loop", 1],
    "end of a run off the loop": ["backend @ default pool", "person.add(alice, None) @ default pool", 1],
    "compaction": ["backend @ default pool", "person.add_nowait(alice, None) @ default pool", 1],
    "compaction off the loop": ["backend @ default pool", "person.add_nowait(alice, None) @ default pool", 1],
    "tool search": ["backend @ default pool", "person.search(alice, None) @ default pool", 0],
    "tool get": ["backend @ default pool", "person.get_memory(alice, printer) @ default pool", 0],
    "tool add": ["backend @ default pool", "person.get_memory(alice, None) @ default pool", "person.create_fact(alice, None) @ default pool", 0],
    "tool update": ["backend @ default pool", "person.update_fact(alice, None) @ default pool", 0],
    "tool delete": ["backend @ default pool", "person.delete_fact(alice, None) @ default pool", 0],
    "route get": ["backend @ default pool", "person.get_memory(alice, None) @ default pool", 0],
    "route reload": ["backend @ default pool", "person.reload_memory(alice, None) @ default pool", 0],
    "route status": ["backend @ default pool", "person.get_memory(alice, None) @ default pool", 0],
    "route export": ["backend @ default pool", "person.get_memory(alice, printer) @ default pool", 0],
    "route create": ["backend @ default pool", "person.create_fact(alice, None) @ default pool", 0],
    "route change": ["backend @ default pool", "person.update_fact(alice, None) @ default pool", 0],
    "route delete": ["backend @ default pool", "person.delete_fact(alice, None) @ default pool", 0],
    "route import": ["backend @ default pool", "person.get_memory(alice, None) @ default pool", "person.import_memory(alice, None) @ default pool", 5],
    "download of all data": ["backend @ default pool", "person.get_memory(alice, None) @ default pool", 0],
    "download, an agent's part": ["backend @ default pool", "person.get_memory(alice, printer) @ default pool", 0],
    "search of several": ["backend @ search pool", "person.search_memories(None, None) @ search pool", 0],
    "route clear": ["backend @ default pool", "person.clear_memory(alice, None) @ default pool", 3],
    "removal of the account": ["backend @ file pool", "person.clear_memory(alice, None) @ file pool", 0],
}
BACKEND = {
    "deletion of an agent": ["backend @ default pool", "person.cancel_by_agent(alice, printer) @ default pool", 0],
    "embedded client, get": ["backend @ default pool", "person.get_memory(alice, None) @ default pool", 0],
    "embedded client, import": ["backend @ default pool", "person.import_memory(alice, None) @ default pool", 0],
    "embedded client, clear": ["backend @ default pool", "person.clear_memory(alice, printer) @ default pool", 0],
}
OWNERS = {
    "get": ["owner? @ loop", "backend @ file pool", "bind owner @ loop", "admit read @ loop", "synth.get_memory(alice, analyst) @ synth pool", "admit read @ loop", 24],
    "export": ["owner? @ loop", "backend @ file pool", "bind owner @ loop", "admit read @ loop", "synth.get_memory(alice, analyst) @ synth pool", "admit read @ loop", 23],
    "create": ["owner? @ loop", "backend @ file pool", "bind owner to write @ loop", "admit read @ loop", "synth.create_fact(alice, analyst) @ synth pool", "admit write @ loop", "admit read @ loop", 39],
    "import": ["owner? @ loop", "backend @ file pool", "bind owner to write @ loop", "admit read @ loop", "synth.import_memory(alice, analyst) @ synth pool", "admit read @ loop", "admit write @ loop", 36],
    "clear": ["owner? @ loop", "backend @ file pool", "bind owner to write @ loop", "admit read @ loop", "synth.clear_memory(alice, analyst) @ synth pool", "admit write in any epoch @ loop", 26],
    "search of several": ["backend @ file pool", "owner? @ loop", "bind owner @ loop", "admit read @ loop", "person.search_memories(None, None) @ search pool", "admit read @ loop", 23],
}
# The first use in a run binds the memory; every use is admitted once more.
# These small memories are read during admission. A large memory can be read
# beforehand, but the run gets it only after access and revision checks.
AGAIN = ["allowed? @ default pool", "backend @ default pool"]
FIRST = [*AGAIN, "bind run @ default pool", "admit read @ loop"]
READ = ["allowed? @ default pool", "admit read @ loop"]
WRITE = ["allowed? @ default pool", "admit write @ loop"]
RUNS = {
    "prompt": [[*FIRST, "synth of a run.get_context(bob, analyst) @ default pool", *READ, 60], [*AGAIN, "synth of a run.get_context(bob, analyst) @ default pool", *READ, 28]],
    "end of a run": [[*FIRST, "synth of a run.add(bob, analyst) @ loop", 48], [*AGAIN, "synth of a run.add(bob, analyst) @ loop", 17]],
    "end of a run off the loop": [[*FIRST, "synth of a run.add(bob, analyst) @ default pool", 48], [*AGAIN, "synth of a run.add(bob, analyst) @ default pool", 17]],
    "compaction": [[*FIRST, "synth of a run.add_nowait(bob, None) @ default pool", 48], [*AGAIN, "synth of a run.add_nowait(bob, None) @ default pool", 17]],
    "compaction off the loop": [[*FIRST, "synth of a run.add_nowait(bob, None) @ default pool", 48], [*AGAIN, "synth of a run.add_nowait(bob, None) @ default pool", 17]],
    "tool search": [[*FIRST, "synth of a run.search(bob, analyst) @ default pool", *READ, 59], [*AGAIN, "synth of a run.search(bob, analyst) @ default pool", *READ, 28]],
    "tool get": [[*FIRST, "synth of a run.read_item(bob, analyst) @ default pool", *READ, 59], [*AGAIN, "synth of a run.read_item(bob, analyst) @ default pool", *READ, 28]],
    "tool add": [[*FIRST, "synth of a run.add_item(bob, analyst) @ default pool", *WRITE, 65], [*AGAIN, "synth of a run.add_item(bob, analyst) @ default pool", *WRITE, 32]],
}


@pytest.mark.asyncio
@sqlite
async def test_a_persons_memory_is_reached_as_ever(shop):
    assert {name: await seen(shop, use) for name, use in for_persons(shop).items()} == PERSONS


@pytest.mark.asyncio
@sqlite
async def test_the_backend_itself_is_asked_as_ever(shop):
    assert {name: await seen(shop, use) for name, use in for_the_backend_itself(shop).items()} == BACKEND


@pytest.mark.asyncio
@sqlite
async def test_an_owner_reaches_a_synths_memory_as_ever(shop):
    assert {name: await seen(shop, use) for name, use in for_owners(shop).items()} == OWNERS


@pytest.mark.asyncio
@sqlite
async def test_a_run_reaches_a_synths_memory_as_ever(shop):
    assert await seen_in_runs(shop) == RUNS


@pytest.mark.asyncio
@sqlite
async def test_a_synth_has_no_memory_under_another_backend(shop):
    """Neither in a run nor for its owner."""
    config = MemoryConfig(manager_class="noop")
    shop.monkeypatch.setattr(app_config, "_app_config", app_config.get_app_config().model_copy(update={"memory": config}))
    shop.monkeypatch.setattr(memory_config, "_memory_config", config)
    shop.monkeypatch.setattr(manager_module, "_memory_manager", NoopMemoryManager())
    run, shop.steps, shop.statements = await shop.synth_run(), [], 0
    with memory_execution_scope(run.context[AGENT_EXECUTION_CONTEXT_KEY]):
        for tool in (tools.memory_search_tool, tools.memory_get_tool):
            assert "unsupported" in json.loads(await asyncio.to_thread(tool.func, run, "toner"))["error"]
        assert await asyncio.to_thread(_get_memory_context, app_config=app_config.get_app_config(), user_id="bob") == ""
    with pytest.raises(NotImplementedError):
        await shop.end(run, "analyst")
    assert shop.statements == 0 and set(shop.steps) == {"allowed? @ default pool"}
    answer = await shop.ask_synth("GET")
    assert (answer.status_code, answer.json()) == (501, {"detail": "The configured memory backend has no qualified instance scope"})
    assert shop.steps[-1] == "owner? @ loop"


# ── The one place ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
@sqlite
async def test_everybody_passes_the_one_place(shop):
    """Each look for the installation's backend is made on behalf of ``reach``."""
    passed, name = [], "deerflow.agents.memory.reach"
    look = manager_module._refresh_judge_for_reloaded_config

    def noted(manager):
        frame = sys._getframe()
        while frame is not None and frame.f_globals.get("__name__") != name:
            frame = frame.f_back
        passed.append(frame is not None)
        return look(manager)

    shop.monkeypatch.setattr(manager_module, "_refresh_judge_for_reloaded_config", noted)
    ways = {**for_persons(shop), **{f"owner, {name}": use for name, use in for_owners(shop).items()}}
    ways |= {f"run, {name}": lambda use=use: in_a_run(shop, use) for name, use in for_runs(shop).items()}
    went = {}
    for use, take in ways.items():
        passed.clear()
        await take()
        went[use] = bool(passed) and all(passed)
    assert [use for use, through in went.items() if not through] == []


async def in_a_run(shop, use):
    await use(await shop.synth_run())


CHANGES = {"end of a run", "end of an agent's run", "end of a run off the loop", "compaction", "compaction off the loop", "tool add", "tool update", "tool delete"}
CHANGES |= {"route create", "route change", "route delete", "route import"}
# A memory is not cleared through what was given out for one use, but by the backend itself.
BY_THE_BACKEND = {"route clear", "removal of the account"}


@pytest.mark.asyncio
@sqlite
async def test_whoever_changes_a_memory_says_so(shop):
    """The default backend does not look at it, so its tests would not show that a caller forgot. What an owner says is in ``OWNERS``."""
    said = set()

    def noted(original):
        def ask(*args, write=False, **kwargs):
            said.add(write)
            return original(*args, write=write, **kwargs)

        return ask

    def itself(original):
        def ask():
            said.add("the backend")
            return original()

        return ask

    async def of_person(*args, write=False, **kwargs):
        manager = await ask_for_person(*args, write=write, **kwargs)
        said.remove("the backend")  # Looked up for this caller, who does not get it.
        said.add(write)
        return manager

    def learns(*args):
        # The same step with a backend that is told what for.
        asked = MagicMock()
        own = PersonMemoryName("alice")
        with patch.object(reach, "takes_names", return_value=True):
            learning(asked, MemoryState(None, False, own, (own,)), [])
        said.add(asked.bind.call_args.kwargs["write"] == own)
        return learning(*args)

    ask_for_person, learning = reach.of_person, reach._learning
    shop.monkeypatch.setattr(reach, "of_person", of_person)
    shop.monkeypatch.setattr(reach, "_learning", learns)
    shop.monkeypatch.setattr(reach, "for_run_sync", noted(reach.for_run_sync))
    for module in (reach, removal):
        shop.monkeypatch.setattr(module, "backend_of_people", itself(module.backend_of_people))
    for uses in (for_persons(shop), {name: lambda use=use: in_a_run(shop, use) for name, use in for_runs(shop).items()}):
        for name, use in uses.items():
            said.clear()
            await use()
            # The search of several memories takes the backend from the one place and changes nothing.
            assert said == (set() if name == "search of several" else {"the backend"} if name in BY_THE_BACKEND else {name in CHANGES}), name


@pytest.mark.asyncio
@sqlite
async def test_only_a_synths_run_goes_on_without_a_memory_that_cannot_be_read(shop):
    """A person's fault is said, as ever: their memory and the record of its clearing are not one row."""
    person, synth = shop.person_run(), await shop.synth_run()
    shop.monkeypatch.setattr(manager_module, "_get_host_memory_manager", MagicMock(side_effect=OSError("gone")))
    for hand_over in (reach.to_learn, lambda *args, **names: asyncio.to_thread(reach.to_learn_sync, *args, **names)):
        with pytest.raises(OSError, match="gone"):
            await hand_over(person, shop.messages(), user_id="alice", agent_name=None)
        assert await hand_over(synth, shop.messages(), user_id="bob", agent_name="analyst") is None


BACKEND_ROOT = Path(__file__).resolve().parents[1]
HARNESS = "packages/harness/deerflow/"
# What hands out a backend or a memory in it. The one place offers the same by other names.
GIVES_A_MEMORY = {"get_memory_manager", "_get_host_memory_manager", "_memory_manager", "get_instance_memory_manager", "instance_memory_backend", "with_storage"}
BACKENDS = {name for path in (BACKEND_ROOT / HARNESS / "agents/memory/backends").glob("*/__init__.py") for name in re.findall(r"^MANAGER_CLASS = (\w+)", path.read_text(encoding="utf-8"), re.MULTILINE)}
MAY_ASK = {
    HARNESS + "agents/memory/reach.py": "the one place",
    HARNESS + "agents/memory/manager.py": "makes the backend",
    HARNESS + "agents/memory/__init__.py": "exports the contract",
    HARNESS + "agent_instances/memory.py": "binds a run's memory, for the one place",
    HARNESS + "client.py": "the embedded client has no host around it",
    "app/gateway/app.py": "starts and stops the backend",
    "app/gateway/routers/agents.py": "stops what waits in the backend for a deleted agent",
}


def gets_a_memory(source):
    """Whether a module uses, by whatever name, something that hands out a backend, or makes a backend. Comments and texts do not count."""
    if not any(word in source for word in (*GIVES_A_MEMORY, *BACKENDS, "import *")):
        return False
    for node in ast.walk(ast.parse(source)):
        match node:
            case ast.Name(id=name) | ast.Attribute(attr=name) | ast.Call(func=ast.Name(id="getattr"), args=[_, ast.Constant(value=name), *_]) if name in GIVES_A_MEMORY:
                return True
            case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)) if name in BACKENDS:
                return True
            case ast.Attribute(value=ast.Name(id=name), attr="from_config") if name in BACKENDS:
                return True
            case ast.ImportFrom(module=module, names=names):
                taken = {alias.name for alias in names}
                if taken & GIVES_A_MEMORY or ("*" in taken and (module or "").startswith("deerflow.agents.memory")):
                    return True
    return False


def test_nobody_goes_past_the_one_place():
    """The other tests see only the callers they know. This one reads the source, so it also finds one that is added later."""
    files = [*(BACKEND_ROOT / HARNESS).rglob("*.py"), *(BACKEND_ROOT / "app").rglob("*.py")]
    asks = {path.relative_to(BACKEND_ROOT).as_posix() for path in files if gets_a_memory(path.read_text(encoding="utf-8"))}
    past = sorted(asks - set(MAY_ASK))
    assert not past, f"{past}: get the memory from agents/memory/reach.py. Only what works on the whole backend, not on one memory in it, belongs in MAY_ASK."
    gone = sorted(set(MAY_ASK) - asks)
    assert not gone, f"{gone}: no longer asks for the backend; take it out of MAY_ASK."


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("from deerflow.agents.memory import get_memory_manager as memory\nmemory()", True),
        ("from deerflow.agents import memory\nmemory.get_memory_manager()", True),
        ("def of(base, storage):\n    return base.with_storage(storage)", True),
        ("from deerflow.agents import memory\ngetattr(memory, 'get_memory_manager')()", True),
        ("from deerflow.agents.memory import manager\nmanager._memory_manager.get_memory()", True),
        ("from deerflow.agents.memory.backends.deermem import deer_mem\ndeer_mem.DeerMem(backend_config={})", True),
        ("def of(DeerMem):\n    return DeerMem.from_config({})", True),
        ("from deerflow.agents.memory import *", True),
        ("from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem\ndef same(base):\n    return type(base) is DeerMem", False),
        ("# get_memory_manager()\ntext = 'get_memory_manager'", False),
    ],
)
def test_a_caller_is_known_by_what_it_uses(source, found):
    assert gets_a_memory(source) is found


def test_the_one_place_can_be_imported_on_the_event_loop():
    """What a run imports first on the loop brings no backend with it: that would read files there."""
    source = """
import sys
import deerflow.agents.memory.reach, deerflow.agents.memory.summarization_hook, deerflow.agents.middlewares.memory_middleware
print([name for name in sys.modules if name == "deerflow.agent_instances.memory" or name.startswith("deerflow.agents.memory.backends")])
"""
    assert subprocess.run([sys.executable, "-c", source], capture_output=True, text=True, check=True, timeout=120).stdout.split() == ["[]"]


# ── The checks before a synth's memory ────────────────────────────────────


@pytest.mark.asyncio
@sqlite
async def test_every_use_of_a_synths_memory_is_admitted_by_the_same_checks(shop):
    """No operation of the storage has a check, or a way to the row, of its own. Only a clearing may write in any epoch."""
    run = await shop.synth_run()
    execution = run.context[AGENT_EXECUTION_CONTEXT_KEY]
    storage = await shop.agents.memory_service.bind(actor=BOB, instance_id=shop.synth.id, execution=execution)
    storage.configure(shop.base._config)
    scope = {"agent_name": "analyst", "user_id": "bob"}
    decision = SimpleNamespace(evicted=[SimpleNamespace(fact_id="f", category="context", score=0, components={})], policy="p", reserved_correction_slots=0)
    operations = {
        "before_extraction": lambda: storage.before_extraction(),
        "get_extraction_watermark": lambda: storage.get_extraction_watermark(execution.thread_id, **scope),
        "set_extraction_watermark": lambda: storage.set_extraction_watermark(execution.thread_id, ("id", "a1"), **scope),
        "load": lambda: storage.load("analyst"),
        "reload": lambda: storage.reload("analyst"),
        "apply_changes": lambda: storage.apply_changes({}, expected_manifest_revision=0, **scope),
        "save": lambda: storage.save({"facts": []}, "analyst"),
        "clear_all": lambda: storage.clear_all(),
        "shown": lambda: storage.shown("analyst"),
        "items_to_learn": lambda: storage.items_to_learn(**scope),
        "learn": lambda: storage.learn(SimpleNamespace(people=set()), thread_id=execution.thread_id, **scope),
        "add_item": lambda: storage.add_item("Toner is in the cellar", "context", 0.5, **scope),
        "change_item": lambda: storage.change_item("f", "Toner is in the attic", None, None, **scope),
        "remove_item": lambda: storage.remove_item("f", **scope),
        "read_item": lambda: storage.read_item("f", **scope),
        "to_choose": lambda: storage.to_choose(**scope),
        "look_up_with_person": lambda: storage.look_up_with_person("toner", 1),
        "to_rank": lambda: storage.to_rank(**scope),
        "page": lambda: storage.page(before=None, search=None, limit=1, **scope),
        "page of a search": lambda: storage.page(before=None, search="toner", limit=1, **scope),
        "get_fact_usage": lambda: storage.get_fact_usage(**scope),
        "record_capacity_eviction": lambda: storage.record_capacity_eviction(decision, max_facts=1, **scope),
    }
    own = {name for name, value in {**vars(ItemStorage), **vars(SqlMemoryStorage)}.items() if callable(value) and not name.startswith("_")}
    # The first three read nothing, the fourth goes through the others, and the last two note the time of a use that was admitted.
    assert own - set(operations) == {"configure", "as_shown", "found", "replace_from_import", "record_fact_accesses", "note_given"}
    shop.monkeypatch.setattr(InstanceMemory, "admit", admit := MagicMock(side_effect=AgentDenied("closed")))
    shop.statements, in_any_epoch = 0, []
    for name, use in operations.items():
        with pytest.raises(AgentDenied, match="closed"):
            await asyncio.to_thread(use)
            pytest.fail(name)
        in_any_epoch += [] if admit.call_args.kwargs["check_epoch"] else [name]
    assert shop.statements == 0 and in_any_epoch == ["clear_all"]
    # Nor does the name of another memory reach one, whatever is done with items.
    for scope in ({"agent_name": "analyst", "user_id": "ann"}, {"agent_name": "other", "user_id": "bob"}):
        for name in ("add_item", "change_item", "remove_item", "read_item", "to_rank", "page", "page of a search", "get_fact_usage", "record_capacity_eviction"):
            with pytest.raises(AgentDenied, match="cannot change the admitted instance scope"):
                await asyncio.to_thread(operations[name])
                pytest.fail(name)


@pytest.mark.asyncio
@sqlite
@pytest.mark.parametrize("reason", ["switched off", "cleared", "access taken", "paused", "no current person"])
async def test_the_checks_refuse_a_use_without_a_storage_too(shop, reason):
    """Whoever keeps the memory asks the same: a write needs the run's epoch, a read finds the current one."""
    memory, run = shop.agents.memory_service, await shop.synth_run()
    scope = (await memory.bind(actor=BOB, instance_id=shop.synth.id, execution=run.context[AGENT_EXECUTION_CONTEXT_KEY])).scope

    async def epoch(session, held):
        assert held.row is await session.get(AgentMemoryRow, shop.synth.id)
        return held.row.epoch

    async def admitted(write):
        """Asked for the row, and for the session of the same transaction."""
        answers = set()
        for use in ({"operation": lambda _session, held: held.row.epoch}, {"in_session": epoch}):
            try:
                answers.add(await asyncio.to_thread(memory.admit, scope, write=write, **use))
            except AgentDenied:
                answers.add("refused")
        [answer] = answers
        return answer

    assert [await admitted(write) for write in (False, True)] == [1, 1]
    if reason == "switched off":
        shop.monkeypatch.setattr(memory_config, "_memory_config", MemoryConfig(enabled=False))
    elif reason == "cleared":
        await shop.synth_route("DELETE")
    elif reason == "no current person":
        shop.monkeypatch.setattr(shop.agents, "_human", AsyncMock(side_effect=AgentDenied("gone")))
    else:
        async with shop.sf() as session, session.begin():
            if reason == "paused":
                (await session.get(AgentInstanceRow, shop.synth.id)).status = "suspended"
            else:
                await session.delete(await session.get(AgentInstanceGrantRow, (shop.synth.id, "bob")))
    assert [await admitted(write) for write in (False, True)] == [2 if reason == "cleared" else "refused", "refused"]


@pytest.mark.asyncio
@sqlite
async def test_no_use_reads_or_leaves_a_fact_of_another_synth(shop):
    """A fact belongs to the synth it is stored for, whatever it says of itself."""
    await shop.synth_route("POST", "/facts", json={"content": "Toner is in the cellar"})
    run = await shop.synth_run()
    storage = await shop.agents.memory_service.bind(actor=BOB, instance_id=shop.synth.id, execution=run.context[AGENT_EXECUTION_CONTEXT_KEY])
    async with shop.sf() as session, session.begin():
        [mine] = await session.run_sync(lambda sync: sync.scalars(select(MemoryItemRow).where(MemoryItemRow.instance_id == shop.synth.id)).all())
        same = {name: getattr(mine, name) for name in MemoryItemRow.__table__.columns.keys() if name not in ("n", "instance_id", "user_id", "text")}
        session.add_all(MemoryItemRow(instance_id=synth, user_id=person, text="Not this synth's", **same) for synth, person in (("another", ""), (shop.synth.id, "bob"), ("", "bob")))

    def contents():
        return [fact["content"] for fact in storage.load("analyst")["facts"]]

    assert await asyncio.to_thread(contents) == ["Toner is in the cellar"]
    change = {"upserts": [{"id": "new", "content": "Paper is in the attic", "scope": {"instanceId": "another"}}]}
    revision = (await asyncio.to_thread(storage.load, "analyst"))["revision"]
    [stored] = (await asyncio.to_thread(storage.apply_changes, change, agent_name="analyst", expected_manifest_revision=revision))["upsertedFacts"]
    assert stored["scope"] == {"instanceId": shop.synth.id} and await asyncio.to_thread(contents) == ["Toner is in the cellar", "Paper is in the attic"]
    assert await asyncio.to_thread(storage.save, {"facts": []}, "analyst") and await asyncio.to_thread(contents) == []
    async with shop.sf() as session:
        assert len((await session.scalars(select(MemoryItemRow))).all()) == 3


@pytest.mark.asyncio
@sqlite
async def test_a_row_that_no_release_writes_is_used_by_nobody(shop):
    await shop.synth_route("POST", "/facts", json={"content": "Toner is in the cellar"})
    memory, run = shop.agents.memory_service, await shop.synth_run()
    scope = (await memory.bind(actor=BOB, instance_id=shop.synth.id, execution=run.context[AGENT_EXECUTION_CONTEXT_KEY])).scope
    async with shop.sf() as session, session.begin():
        (await session.get(AgentMemoryRow, shop.synth.id)).revision = -1
    operation, in_session = MagicMock(), AsyncMock()
    for use in ({"operation": operation}, {"in_session": in_session}):
        with pytest.raises(MemoryStorageCorruption):
            await asyncio.to_thread(memory.admit, scope, write=False, **use)
    assert not operation.called and not in_session.called
