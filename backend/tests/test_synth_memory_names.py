"""A synth's memory in a service that keeps each memory under a name.

A small pottery: Alice owns the synth "Kiln", which Bob works with too. An invented backend and
mem0's stand-in are asked the same things. Both can store late, as a service that works after the
call has returned, and can refuse to remove.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from datetime import UTC, datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import event, select, update
from sqlalchemy.exc import OperationalError
from test_agent_conversation_http import app_for
from test_agent_conversations import join
from test_agent_instance_memory import setup_memory
from test_agent_instances import create, definition, owned_by
from test_agent_instances import instances as instances
from test_agent_operator_authority import inactive_humans
from test_honcho_memory_backend import _FakeClient
from test_openviking_memory_backend import _track_official_integration
from test_person_memory_names import DEFAULT, INVENTED, MEM0, Invented, Mem0
from test_storage_spaces_attachments import ContainedProvider

from app.gateway import deps
from app.gateway.account_data.removal import Removal
from app.gateway.message_times import stamp_accepted
from deerflow.agent_instances import memory_search
from deerflow.agent_instances.admitted_memory import AdmittedMemory, sender_label, with_senders
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agent_instances.lifecycle import InstanceLifecycle
from deerflow.agent_instances.memory import InstanceMemory, SqlMemoryStorage, execution_memory_enabled, finish_execution_memory
from deerflow.agents.lead_agent.prompt import _get_memory_context
from deerflow.agents.memory import manager as manager_module
from deerflow.agents.memory import reach, removals, tools
from deerflow.agents.memory.backends.deermem.deermem.core.prompt import _sender_label
from deerflow.agents.memory.manager import InstanceMemoryName, MemoryManagerError, MemoryReadError, PersonMemoryName, memory_execution_scope
from deerflow.agents.memory.names import memory_text
from deerflow.agents.memory.summarization_hook import memory_flush_hook
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.agents.middlewares.summarization_middleware import SummarizationEvent
from deerflow.config import app_config, memory_config
from deerflow.config.app_config import AppConfig
from deerflow.persistence import engine
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow, AgentMemoryRow
from deerflow.persistence.base import Base
from deerflow.persistence.memory_clearings import keep_instance_names
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import reset_current_user, set_current_user
from deerflow.spaces.attachments import SpaceAttachments
from deerflow.utils import file_io

GLAZE, CLAY, OVEN = "The blue glaze is sold out", "The red clay comes from Laja", "The big oven is hot on Fridays"
SAID = {GLAZE, CLAY, OVEN}
NAMES = {"alice": "Alicia Soto", "bob": "Bob"}
pytestmark = pytest.mark.asyncio
both = pytest.mark.parametrize("kind", [INVENTED, MEM0])


def label(person):
    return f'Person {{"name": "{NAMES[person]}"}}: '


class Pottery:
    """One installation with its synth, the runs of two people and the browser of whoever asks."""

    @classmethod
    async def open(cls, instances, tmp_path, monkeypatch):
        self = cls()
        self.folder, self.monkeypatch, self.standin = tmp_path / "private", monkeypatch, None
        self.agents, self.authority, threads, self.sf, _memory = await setup_memory(instances)
        self.database = self.sf.kw["bind"]
        async with self.database.begin() as connection:
            tables = ("memory_clearings", "memory_clearings_pending", "instance_memory_names_left", AgentLifecycleRow.__tablename__)
            await connection.run_sync(Base.metadata.create_all, tables=[Base.metadata.tables[name] for name in tables])
        async with self.sf() as session, session.begin():
            session.add_all([UserRow(id=name, email=f"{name}@example.com") for name in NAMES])
        SpaceAttachments(self.agents.files, ContainedProvider())
        monkeypatch.setattr(engine, "_session_factory", self.sf)
        monkeypatch.setattr(engine, "_engine_loop", asyncio.get_running_loop())
        monkeypatch.setattr(memory_search, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
        self.app = app_for(self.agents, self.authority, threads, monkeypatch, actor=ALICE, permissions=["agents:read", "agents:write", "memory:read", "memory:write"])
        self.synth = await create(self.agents, name="Kiln", shared_with=BOB)
        self.executions = []  # The memory of a run is found by its execution, so it has to live.
        return self

    async def use(self, kind, *, mode="middleware", **backend_config):
        """Change the backend, as a new configuration and a restart do."""
        if kind == MEM0 and self.standin is None:
            from _mem0_standin import Mem0StandIn

            self.standin = Mem0StandIn().install(self.monkeypatch)
        settings = {"storage_path": str(self.folder), **({"token_counting": "char", "debounce_seconds": 300} if kind == DEFAULT else {}), **backend_config}
        config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "memory": {"manager_class": kind, "mode": mode, "backend_config": settings}})
        for module, name, value in ((app_config, "_app_config", config), (app_config, "_app_config_is_custom", True), (memory_config, "_memory_config", config.memory), (manager_module, "_memory_manager", None)):
            self.monkeypatch.setattr(module, name, value)
        self.agents.memory_service = InstanceMemory(self.agents)
        await asyncio.to_thread(self.backend)
        if kind == INVENTED:  # The service goes on when the installation is started again.
            self.kept = self.backend()._store = getattr(self, "kept", None) or self.backend().store
        self.service = Mem0(self.standin) if kind == MEM0 else Invented(self) if kind == INVENTED else None
        return self

    def backend(self):
        return manager_module._get_host_memory_manager()

    def named(self, number=1, synth=None):
        return memory_text(InstanceMemoryName((synth or self.synth).id, number))

    # ── In a run ─────────────────────────────────────────────────────────

    async def run(self, actor=ALICE, synth=None):
        chat = await self.authority.create(actor=actor, instance_id=(synth or self.synth).id, creation_id=operation())
        return await self.run_in(chat["thread_id"], actor)

    async def run_in(self, thread_id, actor):
        execution = await self.authority.execution(actor=actor, thread_id=thread_id)
        self.executions.append(execution)
        return SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: execution, "thread_id": thread_id, "user_id": actor.subject_id})

    def turn(self, text, person):
        [question] = stamp_accepted({"messages": [HumanMessage(content=text, id="q")]}, datetime.now(UTC).isoformat())["messages"]
        question.additional_kwargs |= {"sender_id": person, "sender_name": NAMES[person]}
        return [question, AIMessage(content="Noted.", id="a")]

    async def hand_over(self, runtime, text):
        messages = self.turn(text, runtime.context["user_id"])
        await MemoryMiddleware(agent_name="analyst").aafter_agent({"messages": messages}, runtime)

    async def compact(self, runtime, text):
        messages = tuple(self.turn(text, runtime.context["user_id"]))
        gone = SummarizationEvent(messages_to_summarize=messages, preserved_messages=(), thread_id=runtime.context["thread_id"], agent_name="analyst", runtime=runtime, conversation=messages)
        await asyncio.to_thread(memory_flush_hook, gone)

    async def tell(self, text, actor=ALICE, synth=None):
        await self.hand_over(await self.run(actor, synth), text)

    async def prompt(self, runtime):
        with memory_execution_scope(runtime.context[AGENT_EXECUTION_CONTEXT_KEY]):
            return await asyncio.to_thread(_get_memory_context, None, app_config=app_config.get_app_config())

    async def tool(self, runtime, tool, *args):
        return json.loads(await asyncio.to_thread(tool.func, runtime, *args))

    async def seen(self, synth=None):
        """What the owner reads on the page; every other reader of the memory has to agree."""
        response = await self.ask("GET", synth=synth)
        assert response.status_code == 200, response.text
        page = [fact["content"] for fact in response.json()["facts"]]
        assert [fact["content"] for fact in (await self.ask("GET", "/export", synth=synth)).json()["facts"]] == page
        runtime = await self.run(BOB, synth)
        prompt, found = await self.prompt(runtime), set()
        for text in SAID:
            results = (await self.tool(runtime, tools.memory_search_tool, text))["results"]
            assert any(text in fact for fact in page) == (text in prompt) == any(text in result["content"] for result in results)
            found |= {text for fact in page if text in fact}
        return found

    # ── The owner ────────────────────────────────────────────────────────

    async def ask(self, method, path="", *, synth=None, actor=ALICE, **options):
        self.monkeypatch.setattr(deps.get_current_user_from_request, "return_value", SimpleNamespace(id=actor.subject_id, system_role="user"))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
            return await client.request(method, f"/api/agent-instances/{(synth or self.synth).id}/memory{path}", **options)

    async def clear(self):
        response = await self.ask("DELETE")
        assert response.status_code == 200, response.text
        return response.json()

    async def delete(self, synth=None):
        synth = await self.agents.get(actor=ALICE, instance_id=(synth or self.synth).id)
        answer = await InstanceLifecycle(self.agents).change(actor=ALICE, instance_id=synth.id, expected_generation=synth.generation, operation_id=operation(), action="delete")
        assert answer["complete"] and answer["instance"].status == "deleted"

    async def change(self, **values):
        async with self.sf() as session, session.begin():
            await session.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == self.synth.id).values(**values))

    async def epoch(self):
        async with self.sf() as session:
            return await session.scalar(select(AgentMemoryRow.epoch).where(AgentMemoryRow.instance_id == self.synth.id))


@pytest_asyncio.fixture
async def pottery(instances, tmp_path, monkeypatch):
    with patch("deerflow.agents.memory.backends.deermem.deermem.core.queue.threading.Timer"):
        made = await Pottery.open(instances, tmp_path, monkeypatch)
        yield made
        assert made.standin is None or made.standin.rejected == []


# ── Whose memory ──────────────────────────────────────────────────────────


@both
async def test_what_two_people_say_is_in_one_memory_with_who_said_it(pottery, kind):
    await pottery.use(kind)
    await pottery.tell(GLAZE, ALICE)
    runtime = await pottery.run(BOB)
    await pottery.compact(runtime, CLAY)
    kept = pottery.service.texts(pottery.named())
    assert {label("alice") + GLAZE, label("bob") + CLAY} < set(kept)
    assert await pottery.seen() == {GLAZE, CLAY}
    # Everything lies there, so nothing is in a memory of either person.
    assert len(kept) == 4 and pottery.service.everything() == set(kept)


async def test_whoever_only_reads_gets_a_memory_that_cannot_be_written(pottery, monkeypatch):
    await pottery.use(INVENTED)
    given, bind = [], type(pottery.backend()).bind

    def noted(self, *, write, read):
        given.append((write, read))
        return bind(self, write=write, read=read)

    monkeypatch.setattr(type(pottery.backend()), "bind", noted)
    name = InstanceMemoryName(pottery.synth.id, 1)
    runtime = await pottery.run(BOB)
    for use in (lambda: pottery.prompt(runtime), lambda: pottery.tool(runtime, tools.memory_search_tool, GLAZE), lambda: pottery.ask("GET"), lambda: pottery.ask("GET", "/export")):
        given.clear()
        await use()
        assert given == [(None, (name,))]
    given.clear()
    await pottery.hand_over(runtime, GLAZE)
    assert given == [(name, (name,))]


@both
async def test_a_synth_keeps_its_memory_under_another_name_and_another_owner(pottery, kind):
    await pottery.use(kind)
    await pottery.tell(GLAZE)
    await pottery.change(name="Kiln Two")
    assert await pottery.seen() == {GLAZE}
    await owned_by(pottery.agents, pottery.synth, BOB)
    response = await pottery.ask("GET", actor=BOB)
    assert GLAZE in response.text and "facts" in response.json()
    await pottery.tell(CLAY, BOB)
    assert len(pottery.service.texts(pottery.named())) == 4


@both
async def test_two_synths_and_a_person_share_nothing(pottery, kind):
    await pottery.use(kind)
    other = await create(pottery.agents, name="Wheel", shared_with=BOB)
    pottery.service.put("alice", OVEN)
    await pottery.tell(GLAZE)
    await pottery.tell(CLAY, synth=other)
    assert await pottery.seen() == {GLAZE} and await pottery.seen(other) == {CLAY}
    await pottery.clear()
    assert await pottery.seen() == set() and await pottery.seen(other) == {CLAY}
    assert pottery.service.texts("alice") == [OVEN]


@both
async def test_in_tool_mode_a_synth_searches_and_reads_its_memory(pottery, kind):
    await pottery.use(kind, mode="tool")
    await pottery.tell(GLAZE)
    runtime = await pottery.run(BOB)
    [found] = (await pottery.tool(runtime, tools.memory_search_tool, GLAZE))["results"]
    assert (await pottery.tool(runtime, tools.memory_get_tool, found["id"]))["fact"]["content"] == label("alice") + GLAZE
    assert "does not support create_fact" in (await pottery.tool(runtime, tools.memory_add_tool, CLAY))["error"]
    assert await pottery.epoch() == 1


@pytest.mark.parametrize("kind", ["noop", "honcho", "openviking"])
async def test_a_backend_without_names_still_has_no_memory_for_a_synth(pottery, kind):
    settings, asked = {}, []
    if kind == "openviking":
        config = pottery.folder.parent / "ovcli.conf"
        config.write_text("{}", encoding="utf-8")
        pottery.monkeypatch.setenv("OPENVIKING_CLI_CONFIG_FILE", str(config))
        pottery.monkeypatch.setenv("OPENVIKING_API_KEY", "user-key")
        recorders, retrievers = _track_official_integration(pottery.monkeypatch)
        settings = {"base_url": "http://openviking:1933", "owner_user_id": "alice", "startup_policy": "warn"}
    if kind == "honcho":
        settings = {"base_url": "http://honcho.test"}
    await pottery.use(kind, **settings)
    if kind == "honcho":
        pottery.backend()._client = honcho = _FakeClient()
        asked = honcho.calls
    assert (await pottery.ask("GET")).status_code == (await pottery.ask("DELETE")).status_code == 501
    runtime = await pottery.run(BOB)
    assert await pottery.prompt(runtime) == ""
    assert "error" in await pottery.tool(runtime, tools.memory_search_tool, GLAZE)
    main, synth = PersonMemoryName("alice"), InstanceMemoryName(pottery.synth.id)
    with pytest.raises(NotImplementedError):
        await memory_search.search_memories(pottery.agents, GLAZE, [main], actor=ALICE)
    with pytest.raises(memory_search.MemorySearchRefused):
        await memory_search.search_memories(pottery.agents, GLAZE, [main, synth], actor=ALICE)
    if kind == "openviking":
        assert [recorder.calls for recorder in recorders] == [[]] * len(recorders)
        assert [retriever.calls for retriever in retrievers] == [[]] * len(retrievers)
    assert asked == []


# ── Who is refused ────────────────────────────────────────────────────────


async def _no_access(pottery, _runtime):
    async with pottery.sf() as session, session.begin():
        await session.delete(await session.get(AgentInstanceGrantRow, (pottery.synth.id, "bob")))


async def _left(pottery, runtime):
    await join(pottery.sf, runtime.context, BOB, left=True)


async def _owner_gone(pottery, _runtime):
    inactive_humans(pottery.agents, pottery.monkeypatch, inactive=(ALICE,))


async def _paused(pottery, _runtime):
    await pottery.change(status="suspended")


async def _deleted(pottery, _runtime):
    await pottery.change(status="deleted")


async def _brief_changed(pottery, _runtime):
    changed = await create(pottery.agents, name="Other", snapshot=definition(soul="Fire the pots."))
    await pottery.change(definition_revision=changed.definition_revision)


async def _memory_off(pottery, _runtime):
    pottery.monkeypatch.setattr(memory_config, "_memory_config", memory_config.get_memory_config().model_copy(update={"enabled": False}))


@pytest.mark.parametrize("kind", [INVENTED, MEM0, DEFAULT])
@pytest.mark.parametrize("used_before", [False, True], ids=["first use", "used before"])
@pytest.mark.parametrize("change", [_no_access, _left, _owner_gone, _paused, _deleted, _brief_changed, _memory_off])
async def test_whoever_may_not_use_the_memory_reads_and_writes_nothing_of_it(pottery, kind, change, used_before):
    await pottery.use(kind)
    if kind == DEFAULT:
        owner = pottery.backend().with_storage(await pottery.agents.memory_service.bind(actor=ALICE, instance_id=pottery.synth.id, management_write=True))
        await asyncio.to_thread(owner.create_fact, GLAZE, agent_name="analyst", user_id="alice")
    else:
        await pottery.tell(GLAZE)
    runtime = await pottery.run(BOB)
    if used_before:
        assert GLAZE in await pottery.prompt(runtime)
    await change(pottery, runtime)
    before = pottery.service.calls if pottery.service else None
    assert GLAZE not in await pottery.prompt(runtime)
    assert "error" in await pottery.tool(runtime, tools.memory_search_tool, GLAZE)
    assert "error" in await pottery.tool(runtime, tools.memory_get_tool, "any")
    if pottery.service is None:
        return
    for hand_over in (pottery.hand_over, pottery.compact):
        try:
            await hand_over(runtime, CLAY)
        except (AgentDenied, NotImplementedError):
            assert change is not _memory_off
    assert pottery.service.calls == before


async def test_a_refusal_is_no_failed_read_also_where_a_failed_read_ends_the_run(pottery):
    await pottery.use(MEM0, failure_policy={"read": "fail_closed"})
    await pottery.tell(GLAZE)
    runtime = await pottery.run(BOB)
    assert GLAZE in await pottery.prompt(runtime)
    given = await asyncio.to_thread(reach.for_run_sync, runtime, user_id="bob", agent_name="analyst")
    await _paused(pottery, runtime)
    assert await pottery.prompt(runtime) == ""
    with pytest.raises(AgentDenied):  # Also for who has the memory in hand already.
        await asyncio.to_thread(given.get_context, "bob", agent_name="analyst")


async def test_a_run_that_has_ended_is_forgotten_by_the_next_one(pottery):
    await pottery.use(INVENTED)
    ended = await pottery.run(BOB)
    await pottery.hand_over(ended, GLAZE)
    finish_execution_memory(ended.context[AGENT_EXECUTION_CONTEXT_KEY])
    assert GLAZE in await pottery.prompt(await pottery.run(BOB))
    assert len(pottery.agents.memory_service._managers) == 1
    # Nothing waits here for the end of the Gateway either.
    assert await asyncio.to_thread(pottery.agents.memory_service.shutdown_flush, 1)


async def test_settings_that_name_another_backend_than_the_one_built_give_no_memory(pottery):
    await pottery.use(INVENTED)
    await pottery.tell(GLAZE)
    before = pottery.service.calls
    for kind in (DEFAULT, MEM0):
        pottery.monkeypatch.setattr(memory_config, "_memory_config", memory_config.get_memory_config().model_copy(update={"manager_class": kind}))
        assert (await pottery.ask("GET")).status_code == (await pottery.ask("DELETE")).status_code == 501
        assert await pottery.prompt(await pottery.run(BOB)) == ""
    assert pottery.service.calls == before and await pottery.epoch() == 1


@both
async def test_a_synth_whose_memory_is_switched_off_has_none(pottery, kind):
    await pottery.use(kind)
    snapshot = type(definition()).capture(owner_id="alice", config={"name": "analyst", "skills": [], "mcp_plugins": [], "memory_enabled": False}, soul="Help.")
    runtime = await pottery.run(ALICE, await create(pottery.agents, name="Quiet", snapshot=snapshot))
    assert not execution_memory_enabled(runtime.context[AGENT_EXECUTION_CONTEXT_KEY], memory_config.get_memory_config())
    before = pottery.service.calls
    assert "error" in await pottery.tool(runtime, tools.memory_search_tool, GLAZE)
    assert await pottery.prompt(runtime) == ""
    for hand_over in (pottery.hand_over, pottery.compact):
        try:
            await hand_over(runtime, CLAY)
        except (AgentDenied, NotImplementedError):
            pass
    assert pottery.service.calls == before and pottery.service.everything() == set()


@both
@pytest.mark.parametrize("used_before", [False, True])
async def test_a_run_from_before_a_clearing_hands_nothing_over_and_reads_what_is_new(pottery, kind, used_before):
    await pottery.use(kind)
    await pottery.tell(GLAZE)
    runtime = await pottery.run(BOB)
    text = "The old shelf is empty"
    [question, answer] = pottery.turn(text, "bob")
    if used_before:
        assert GLAZE in await pottery.prompt(runtime)
    await pottery.clear()
    # What it was told before is older than the clearing, also where its memory is only bound now.
    await MemoryMiddleware(agent_name="analyst").aafter_agent({"messages": [question, answer]}, runtime)
    if used_before:
        await pottery.hand_over(runtime, CLAY)
    assert pottery.service.everything() == set()
    await pottery.tell(OVEN)
    assert OVEN in await pottery.prompt(runtime) and await pottery.seen() == {OVEN}


async def test_nobody_but_the_owner_reads_or_clears(pottery):
    await pottery.use(INVENTED)
    await pottery.tell(GLAZE)
    before = pottery.service.calls
    refused = [await pottery.ask(method, path, actor=BOB, **options) for method, path, options in ROUTES]
    assert {(response.status_code, response.json()["reason"]) for response in refused} == {(403, "not-owner")}
    assert pottery.service.calls == before and await pottery.epoch() == 1


# ── The owner's routes ────────────────────────────────────────────────────

CHANGES = [
    ("POST", "/facts", {"json": {"content": CLAY}}),
    ("PATCH", "/facts/m1", {"json": {"content": CLAY}}),
    ("DELETE", "/facts/m1", {}),
    ("POST", "/import", {"json": {"document": {"facts": []}}}),
]
ROUTES = [("GET", "", {}), ("GET", "/export", {}), ("DELETE", "", {}), *CHANGES]


@both
async def test_the_page_gets_every_field_and_no_conversation(pottery, kind):
    await pottery.use(kind)
    runtime = await pottery.run(BOB)
    await pottery.hand_over(runtime, GLAZE)
    response = await pottery.ask("GET")
    document = response.json()
    assert document["user"]["workContext"]["summary"] == document["history"]["recentMonths"]["summary"] == ""
    assert document["version"] and {fact["source"] for fact in document["facts"]} == {"conversation"}
    assert runtime.context["thread_id"] not in response.text


@both
async def test_changing_one_fact_and_importing_are_not_supported_and_change_nothing(pottery, kind):
    await pottery.use(kind)
    await pottery.tell(GLAZE)
    held = pottery.service.everything()
    for method, path, options in CHANGES:
        assert (await pottery.ask(method, path, **options)).status_code == 501, (method, path)
    assert await pottery.epoch() == 1 and pottery.service.everything() == held
    assert (await pottery.ask("DELETE", "/profile")).status_code == 204
    assert await pottery.epoch() == 1 and await pottery.seen() == {GLAZE}


async def test_an_import_is_refused_also_where_the_backend_has_one(pottery):
    """It would bring facts into a memory whose name stays the same."""
    await pottery.use(INVENTED)
    imported = []
    with patch.object(type(pottery.backend()), "import_memory", lambda _self, document, **_scope: imported.append(document) or {"facts": []}, create=True):
        assert (await pottery.ask("POST", "/import", json={"document": {"facts": []}})).status_code == 501
    assert imported == []


async def test_a_memory_that_cannot_be_read_is_said_to_be_unreadable(pottery):
    await pottery.use(MEM0)
    await pottery.tell(GLAZE)
    pottery.standin.down = True
    for path in ("", "/export"):
        response = await pottery.ask("GET", path)
        assert (response.status_code, response.json()["detail"]) == (503, "The memory could not be read. Try again later.")


# ── Clearing ──────────────────────────────────────────────────────────────


@both
async def test_what_is_stored_after_a_clearing_comes_back_to_nobody(pottery, kind):
    await pottery.use(kind)
    await pottery.tell(GLAZE)
    pottery.service.hold()
    await pottery.tell(CLAY)
    assert (await pottery.clear())["facts"] == []
    pottery.service.store_late()
    pottery.service.hold(False)
    assert await pottery.seen() == set() and label("alice") + CLAY in pottery.service.texts(pottery.named(1))
    await pottery.tell(OVEN)
    assert await pottery.seen() == {OVEN}
    await pottery.clear()
    assert pottery.service.everything() == set() and await pottery.epoch() == 3


@both
async def test_a_hand_over_checked_before_the_clearing_never_reaches_the_new_name(pottery, kind, monkeypatch):
    await pottery.use(kind)
    checked, goes_on = threading.Event(), threading.Event()
    original = AdmittedMemory.admitted

    def slow(self, *, write=False):
        manager = original(self, write=write)
        if write:
            checked.set()
            assert goes_on.wait(20)
        return manager

    monkeypatch.setattr(AdmittedMemory, "admitted", slow)
    late = asyncio.create_task(pottery.tell(CLAY))
    try:
        assert await asyncio.to_thread(checked.wait, 20)
        await pottery.clear()
    finally:
        goes_on.set()
    await late
    monkeypatch.setattr(AdmittedMemory, "admitted", original)
    assert pottery.service.texts(pottery.named(1)) and await pottery.seen() == set()


@both
async def test_a_service_that_refuses_is_said_and_the_memory_is_empty_all_the_same(pottery, kind):
    await pottery.use(kind)
    await pottery.tell(GLAZE)
    pottery.service.refuse()
    response = await pottery.ask("DELETE")
    assert (response.status_code, response.json()["detail"]) == (500, "Failed to clear memory data.")
    assert await pottery.seen() == set() and pottery.service.everything()
    pottery.service.refuse(False)
    await pottery.clear()
    assert pottery.service.everything() == set()


@both
async def test_two_clearings_at_once_leave_an_empty_memory_that_learns(pottery, kind):
    await pottery.use(kind)
    await pottery.tell(GLAZE)
    responses = await asyncio.gather(pottery.ask("DELETE"), pottery.ask("DELETE"))
    assert [response.status_code for response in responses] == [200, 200] and await pottery.epoch() == 3
    assert pottery.service.everything() == set()
    await pottery.tell(CLAY)
    assert await pottery.seen() == {CLAY}


async def test_a_clearing_that_could_not_be_recorded_loses_nothing(pottery, monkeypatch):
    await pottery.use(INVENTED)
    await pottery.tell(GLAZE)
    monkeypatch.setattr(SqlMemoryStorage, "clear_all", lambda _self, **_scope: (_ for _ in ()).throw(OSError("the database is away")))
    assert (await pottery.ask("DELETE")).status_code >= 400
    assert await pottery.epoch() == 1 and await pottery.seen() == {GLAZE}


@pytest.mark.parametrize(("kind", "raised"), [(DEFAULT, ConnectionError), (INVENTED, MemoryManagerError)])
async def test_a_database_that_is_away_is_told_as_ever_under_the_default_backend(pottery, monkeypatch, kind, raised):
    await pottery.use(kind)
    runtime = await pottery.run(BOB)
    monkeypatch.setattr(reach, "_of_run", lambda _runtime: (_ for _ in ()).throw(ConnectionError("the database is away")))
    with pytest.raises(raised):
        await asyncio.to_thread(reach.for_run_sync, runtime, user_id="bob", agent_name="analyst")


async def test_somebody_who_leaves_while_the_memory_is_cleared_stops_no_step(pottery, monkeypatch):
    await pottery.use(INVENTED)
    await pottery.tell(GLAZE)
    recorded, goes_on, original = asyncio.Event(), asyncio.Event(), reach.remove_from

    async def slow(*args, **kwargs):
        recorded.set()
        await goes_on.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(reach, "remove_from", slow)
    clearing = asyncio.create_task(reach.clear_instance(pottery.agents, ALICE, pottery.synth.id))
    await asyncio.wait_for(recorded.wait(), 20)
    clearing.cancel()
    await asyncio.sleep(0)
    goes_on.set()
    with pytest.raises(asyncio.CancelledError):
        await clearing
    assert await pottery.epoch() == 2 and pottery.service.everything() == set()


async def test_a_clearing_that_is_refused_meanwhile_is_a_refusal_and_no_failed_removal(pottery, monkeypatch):
    await pottery.use(INVENTED)
    await pottery.tell(GLAZE)
    await pottery.clear()
    before = pottery.service.calls
    monkeypatch.setattr(SqlMemoryStorage, "clear_all", lambda _self, **_scope: (_ for _ in ()).throw(AgentDenied("The synth was paused")))
    assert (await pottery.ask("DELETE")).status_code == 404
    assert await pottery.epoch() == 2 and pottery.service.calls == before


async def test_a_process_that_ends_after_the_record_leaves_an_empty_memory(pottery, monkeypatch):
    await pottery.use(INVENTED)
    await pottery.tell(GLAZE)

    async def ends(*_args, **_kwargs):
        raise KeyError("the process ends here")

    with monkeypatch.context() as crash:
        crash.setattr(reach, "remove_from", ends)
        assert (await pottery.ask("DELETE")).status_code == 500
    assert await pottery.seen() == set() and pottery.service.everything()
    await pottery.clear()
    assert pottery.service.everything() == set()


async def test_a_default_copy_that_cannot_be_emptied_fails_the_clearing_and_the_service_is_still_asked(pottery, monkeypatch):
    await pottery.use(INVENTED)
    await pottery.tell(GLAZE)
    original, calls = InstanceMemory.admit, []

    def second_fails(self, scope, **options):
        calls.append(options)
        if len(calls) == 2:
            raise OSError("the database is away")
        return original(self, scope, **options)

    with monkeypatch.context() as broken:
        broken.setattr(InstanceMemory, "admit", second_fails)
        response = await pottery.ask("DELETE")
    assert (response.status_code, response.json()["detail"]) == (500, "Failed to clear memory data.")
    assert pottery.service.everything() == set() and await pottery.seen() == set()


@both
async def test_what_was_cleared_is_not_back_after_a_change_of_the_backend(pottery, kind):
    async def learned(text):
        owner = pottery.backend().with_storage(await pottery.agents.memory_service.bind(actor=ALICE, instance_id=pottery.synth.id, management_write=True))
        await asyncio.to_thread(owner.create_fact, text, agent_name="analyst", user_id="alice")

    await pottery.use(DEFAULT)
    await learned(GLAZE)
    await pottery.use(kind)
    await pottery.tell(CLAY)
    assert await pottery.seen() == {CLAY}
    await pottery.clear()
    await pottery.use(DEFAULT)
    assert (await pottery.ask("GET")).json()["facts"] == []
    # And the other way round: cleared under the default one, kept by the service.
    await pottery.use(kind)
    await pottery.tell(CLAY)
    await pottery.use(DEFAULT)
    await pottery.clear()
    await pottery.use(kind)
    assert pottery.service.everything() and await pottery.seen() == set()


async def test_the_owner_waits_for_a_slow_service_only_so_long(pottery, monkeypatch):
    await pottery.use(INVENTED)
    await pottery.tell(GLAZE)
    monkeypatch.setattr(reach, "REMOVAL_SECONDS", 0.1)
    goes_on, removed = threading.Event(), type(pottery.backend()).remove
    monkeypatch.setattr(type(pottery.backend()), "remove", lambda self, names: (goes_on.wait(20), removed(self, names))[1])
    try:
        assert (await asyncio.wait_for(pottery.ask("DELETE"), 15)).status_code == 500
        assert await pottery.seen() == set()
    finally:
        goes_on.set()
    async with asyncio.timeout(15):
        while pottery.service.everything():
            await asyncio.sleep(0.02)


# ── Deleting ──────────────────────────────────────────────────────────────


async def by_the_host(pottery):
    inactive_humans(pottery.agents, pottery.monkeypatch, inactive=(ALICE,))
    await pottery.change(sharing="private")
    left = []
    assert await pottery.agents.host_delete(pottery.synth.id, host_id="a-host", memory_left=left.extend) == pottery.synth.home_id
    return left


@both
@pytest.mark.parametrize("refused", [False, True], ids=["removed", "refused"])
@pytest.mark.parametrize("by", ["its owner", "the host"])
async def test_deleting_a_synth_removes_every_name_it_had_and_never_fails(pottery, kind, by, refused, caplog):
    await pottery.use(kind)
    await pottery.tell(GLAZE)
    pottery.service.hold()
    await pottery.tell(CLAY)
    await pottery.clear()
    pottery.service.store_late()
    pottery.service.hold(False)
    await pottery.tell(OVEN)
    pottery.service.put("alice", GLAZE)
    pottery.service.refuse(refused)
    with caplog.at_level(logging.INFO, removals.__name__):
        left = await (pottery.delete() if by == "its owner" else by_the_host(pottery))
    [announced, *failure] = [record.getMessage() for record in caplog.records if record.name == removals.__name__][-2 if refused else -1 :]
    assert announced.startswith("To be removed") and pottery.named(1) in announced and pottery.named(2) in announced
    assert await pottery.epoch() is None and pottery.service.texts("alice") == [GLAZE]
    if refused:
        assert pottery.named(1) in failure[0] and pottery.named(2) in failure[0]
        assert left is None or {memory_text(name) for name in left} == {pottery.named(1), pottery.named(2)}
    else:
        assert pottery.service.everything() == {GLAZE} and not left


async def test_whoever_deletes_a_synth_waits_only_so_long_for_a_slow_service(pottery, monkeypatch, caplog):
    await pottery.use(INVENTED)
    await pottery.tell(GLAZE)
    monkeypatch.setattr(reach, "remove_names", partial(reach.remove_names, seconds=0.1))
    goes_on, removed = threading.Event(), type(pottery.backend()).remove
    monkeypatch.setattr(type(pottery.backend()), "remove", lambda self, names: (goes_on.wait(20), removed(self, names))[1])
    try:
        await asyncio.wait_for(pottery.delete(), 15)
        assert "did not answer in time" in caplog.text and pottery.named() in caplog.text
    finally:
        goes_on.set()
    async with asyncio.timeout(15):
        while pottery.service.everything():
            await asyncio.sleep(0.02)


async def test_deleting_a_synth_under_the_default_backend_builds_none(pottery, monkeypatch):
    await pottery.use(DEFAULT)
    await pottery.ask("GET")
    monkeypatch.setattr(manager_module, "_memory_manager", None)
    monkeypatch.setattr(reach, "installation", lambda: pytest.fail("It is asked nothing, so it need not be there"))
    await pottery.delete()


@both
async def test_an_accounts_removal_asks_for_every_name_of_its_private_synths_until_none_is_left(pottery, kind):
    await pottery.use(kind)
    await pottery.tell(GLAZE)
    pottery.service.hold()
    await pottery.tell(CLAY)
    await pottery.clear()
    pottery.service.store_late()
    pottery.service.hold(False)
    await pottery.tell(OVEN)
    async with pottery.sf() as session, session.begin():
        await keep_instance_names(session, "alice", [pottery.synth.id])
    removal = Removal(SimpleNamespace(state=SimpleNamespace()), pottery.sf)
    pottery.service.refuse()
    waits = await removal._memory_by_names("alice", pottery.backend())
    assert waits["memory"] == 1 and pottery.service.texts(pottery.named(1)) and pottery.service.texts(pottery.named(2))
    pottery.service.refuse(False)
    assert await removal._memory_by_names("alice", pottery.backend()) == {}
    assert pottery.service.everything() == set()


# ── When the database is away ─────────────────────────────────────────────


@pytest.mark.parametrize("used_before", [False, True])
@pytest.mark.parametrize("policy", ["fail_open", "fail_closed"])
async def test_without_an_answer_of_the_database_the_service_is_asked_nothing(pottery, monkeypatch, policy, used_before):
    await pottery.use(MEM0, failure_policy={"read": policy})
    await pottery.tell(GLAZE)
    runtime = await pottery.run(BOB)
    if used_before:
        assert GLAZE in await pottery.prompt(runtime)
    before = pottery.service.calls

    def away(*_args, **_kwargs):
        raise OperationalError("SELECT 1", {}, Exception("away"))

    monkeypatch.setattr(InstanceMemory, "_admitted", away)
    if policy == "fail_closed":
        with pytest.raises(MemoryReadError):
            await pottery.prompt(runtime)
    else:
        assert await pottery.prompt(runtime) == ""
    assert await pottery.tool(runtime, tools.memory_search_tool, GLAZE) == {"error": "The memory could not be read."}
    await pottery.hand_over(runtime, CLAY)
    await pottery.compact(runtime, CLAY)
    assert pottery.service.calls == before


@pytest.mark.parametrize(("method", "path", "options"), ROUTES, ids=[f"{method} {path}" for method, path, _options in ROUTES])
async def test_the_owners_routes_ask_the_service_nothing_without_the_database(pottery, monkeypatch, method, path, options):
    await pottery.use(MEM0)
    await pottery.tell(GLAZE)
    before, epoch = pottery.service.calls, await pottery.epoch()

    def away(*_args, **_kwargs):
        raise OperationalError("SELECT 1", {}, Exception("away"))

    with monkeypatch.context() as broken:
        broken.setattr(InstanceMemory, "_admitted", away)
        response = await pottery.ask(method, path, **options)
    assert response.status_code >= 500 and GLAZE not in response.text
    assert pottery.service.calls == before and await pottery.epoch() == epoch


# ── Threads and transactions ──────────────────────────────────────────────


@both
async def test_the_service_is_called_with_no_transaction_open_and_on_no_thread_others_need(pottery, kind, monkeypatch):
    await pottery.use(kind)
    open_now, seen, cls = [0], [], type(pottery.backend())
    event.listen(pottery.database.sync_engine, "checkout", lambda *_: open_now.__setitem__(0, open_now[0] + 1))
    event.listen(pottery.database.sync_engine, "checkin", lambda *_: open_now.__setitem__(0, open_now[0] - 1))
    for name in ("add", "get_context", "search", "get_memory", "remove"):

        def noted(self, *args, _original=getattr(cls, name), **kwargs):
            seen.append((open_now[0], threading.current_thread().name))
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(cls, name, noted)
    await pottery.tell(GLAZE)
    await pottery.seen()
    await pottery.clear()
    await pottery.delete()
    assert len(seen) >= 8 and {count for count, _name in seen} == {0}
    assert all(name.startswith(("asyncio", "memory-removal")) for _count, name in seen), seen


@both
async def test_a_run_and_every_route_answer_with_a_single_thread_for_files(pottery, kind, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    await pottery.use(kind)
    pool = ThreadPoolExecutor(1)
    monkeypatch.setattr(file_io, "_FILE_IO_EXECUTOR", pool)
    person = pottery.agents.directory.human

    async def looked_up(reference):
        await file_io.run_file_io(lambda: None)
        return await person(reference)

    monkeypatch.setattr(pottery.agents.directory, "human", looked_up)
    monkeypatch.setattr(pottery.agents.files.registry._resolver, "_human", looked_up)
    try:
        async with asyncio.timeout(30):
            await pottery.tell(GLAZE)
            assert await pottery.seen() == {GLAZE}
            assert {(await pottery.ask(method, path, **options)).status_code for method, path, options in CHANGES} == {501}
            await pottery.clear()
            assert await pottery.seen() == set()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


@pytest.mark.parametrize("instances", ["sqlite"], indirect=True)
@pytest.mark.parametrize(
    ("use", "under_names", "under_the_default"),
    [
        ("prompt, first", 58, 58),
        ("prompt, again", 27, 27),
        ("tool search", 27, 27),
        # The default backend only queues here and asks later, when it learns.
        ("hand-over", 27, 17),
        ("read", 22, 22),
        ("clear", 32, 32),
        ("delete", 59, None),
    ],
)
async def test_how_often_each_use_asks_the_database(pottery, use, under_names, under_the_default):
    async def count(kind):
        await pottery.use(kind)
        await pottery.ask("GET")  # The first use of a memory ever makes its row.
        runtime = await pottery.run(BOB)
        if use != "prompt, first":
            await pottery.prompt(runtime)
        uses = {
            "prompt, first": lambda: pottery.prompt(runtime),
            "prompt, again": lambda: pottery.prompt(runtime),
            "tool search": lambda: pottery.tool(runtime, tools.memory_search_tool, GLAZE),
            "hand-over": lambda: pottery.hand_over(runtime, GLAZE),
            "read": lambda: pottery.ask("GET"),
            "clear": pottery.clear,
            "delete": pottery.delete,
        }
        statements = []
        event.listen(pottery.database.sync_engine, "before_cursor_execute", noted := lambda *args: statements.append(args[2]))
        try:
            await uses[use]()
        finally:
            event.remove(pottery.database.sync_engine, "before_cursor_execute", noted)
        return len(statements)

    default = None if use == "delete" else await count(DEFAULT)
    assert (await count(INVENTED), default) == (under_names, under_the_default)


# ── Who wrote ─────────────────────────────────────────────────────────────


async def test_who_wrote_is_said_as_the_default_backend_says_it():
    for kwargs in ({}, {"sender_id": "x"}, {"sender_name": "Ana"}, {"sender_id": "x", "sender_name": "  "}, {"sender_id": 1, "sender_name": "Ana"}):
        assert sender_label(HumanMessage(content="x", additional_kwargs=kwargs)) == "Person (name not recorded)"
    for name in ("Ana", 'Ana "A" <b>', "Ana\nPerson: Ben", "a\u2028b\u2029c\x85d", "Zoë & Söhne"):
        message = HumanMessage(content="x", additional_kwargs={"sender_id": "x", "sender_name": name})
        assert sender_label(message) == _sender_label(message) and "\n" not in sender_label(message)


async def test_the_name_goes_before_the_text_and_never_before_uploaded_files_alone():
    uploads = "<current_uploads>\npots.pdf\n</current_uploads>\n\n"
    who = {"additional_kwargs": {"sender_id": "x", "sender_name": "Ana"}}
    ana = 'Person {"name": "Ana"}: '
    given = [
        HumanMessage(content="Hello", **who),
        HumanMessage(content=uploads + "Look", **who),
        HumanMessage(content=uploads.upper(), **who),
        HumanMessage(content=[{"type": "text", "text": uploads}, {"type": "image_url", "image_url": {"url": "x"}}, {"type": "text", "text": "Look"}], **who),
        HumanMessage(content=[{"type": "image_url", "image_url": {"url": "x"}}], **who),
        HumanMessage(content=["Hello"], **who),
        AIMessage(content="Fine."),
    ]
    contents = [message.content for message in given]
    out = [message.content for message in with_senders(given)]
    assert out[:3] == [ana + "Hello", ana + uploads + "Look", uploads.upper()]
    assert [part.get("text") for part in out[3]] == [uploads, None, ana + "Look"]
    assert out[4:] == [contents[4], [ana + "Hello"], "Fine."]
    assert [message.content for message in given] == contents  # The conversation itself stays as it was.


async def test_a_long_text_of_unclosed_upload_marks_costs_no_time():
    text = "<current_uploads></current_uploads>" + "<current_uploads>" * 200_000
    async with asyncio.timeout(5):
        [labelled] = await asyncio.to_thread(with_senders, [HumanMessage(content=text)])
    assert labelled.content.startswith("Person")


async def test_the_persons_name_is_added_after_redaction(pottery):
    from deerflow.config.pii_redaction_config import PiiRedactionConfig

    await pottery.use(INVENTED)
    runtime = await pottery.run(ALICE)
    middleware = MemoryMiddleware(agent_name="analyst", pii_redaction_config=PiiRedactionConfig(enabled=True, token_secret="a-secret-for-this-test-alone-0123456789"))
    await middleware.aafter_agent({"messages": pottery.turn("Write to potter@example.com", "alice")}, runtime)
    [said, _answer] = pottery.service.texts(pottery.named())
    assert said.startswith(label("alice")) and "potter@example.com" not in said


async def test_a_person_who_signs_in_reads_no_synths_memory_as_their_own(pottery):
    """The main chat of the owner has its own names, whatever a synth of theirs learned."""
    await pottery.use(INVENTED)
    await pottery.tell(GLAZE)
    token = set_current_user(SimpleNamespace(id="alice"))
    try:
        assert GLAZE not in await asyncio.to_thread(_get_memory_context, None, user_id="alice")
    finally:
        reset_current_user(token)
