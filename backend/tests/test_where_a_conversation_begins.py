"""A conversation is at least as old as anything it holds.

A conversation says so in ``threads_meta.began_at`` when that is before the
moment it was made. A task says when its prompt last became what it is, which
is where a launch that makes a new conversation begins.
"""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from _router_auth_helpers import make_authed_test_app
from fastapi import Request
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import empty_checkpoint, uuid6
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from sqlalchemy import event, update
from test_gateway_services import _make_start_run_persistence_context, _stub_app_config  # noqa: F401
from test_scheduled_task_router_behavior import OWNER, http  # noqa: F401
from test_threads_router import _RawStateAccessor

from app.gateway.auth.models import User
from app.gateway.authz import AuthContext
from app.gateway.conversation_snapshots import AssistantAnswerer
from app.gateway.deps import get_config
from app.gateway.routers import continued_conversations, scheduled_tasks, threads
from deerflow.config.app_config import AppConfig
from deerflow.config.database_config import DatabaseConfig
from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine_from_config
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.shared_publications.sql import SharedPublicationRepository
from deerflow.persistence.thread_meta import ThreadMetaRepository
from deerflow.persistence.thread_meta.beginning import OLD, Beginning, conversation_began
from deerflow.persistence.thread_meta.memory import MemoryThreadMetaStore
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs.manager import EditReplayVisibility, RunManager

ALICE = User(id=UUID("00000000-0000-0000-0000-0000000000a1"), email="alice@example.com", password_hash="x", system_role="admin")
BOB = User(id=UUID("00000000-0000-0000-0000-0000000000b2"), email="bob@example.com", password_hash="x", system_role="admin")
ANN, BEN = str(ALICE.id), str(BOB.id)
LONG_AGO = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def at(value):
    """A stored time, which SQLite gives back without its zone."""
    return value if value is None or value.tzinfo else value.replace(tzinfo=UTC)


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def store(request, tmp_path):
    if request.param == "postgres":
        uri = os.getenv("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI")
        await init_engine_from_config(DatabaseConfig(backend="postgres", postgres_url=uri, postgres_schema=f"beginning_{uuid4().hex}"))
        try:
            yield ThreadMetaRepository(get_session_factory())
        finally:
            await close_engine()
        return
    await init_engine_from_config(DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)))
    try:
        yield ThreadMetaRepository(get_session_factory())
    finally:
        await close_engine()


async def row(thread_id):
    async with get_session_factory()() as session:
        found = await session.get(ThreadMetaRow, thread_id)
        return SimpleNamespace(began_at=at(found.began_at), began_as=found.began_as, created_at=at(found.created_at), updated_at=at(found.updated_at))


async def began(thread_id):
    async with get_session_factory()() as session:
        return await conversation_began(session, thread_id)


async def made(store, thread_id, user_id=ANN, *, long_ago=False, **more):
    await store.create(thread_id, user_id=user_id, **more)
    if long_ago:
        async with get_session_factory()() as session, session.begin():
            await session.execute(update(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread_id).values(created_at=LONG_AGO))
    return thread_id


class Statements:
    """The statements one piece of work sends."""

    def __enter__(self):
        self.sent = []
        self.engine = get_engine().sync_engine
        event.listen(self.engine, "before_cursor_execute", self._record)
        return self

    def _record(self, _connection, _cursor, statement, *_args):
        if not statement.startswith(("BEGIN", "SET ", "PRAGMA")):
            self.sent.append(statement)

    def __exit__(self, *_error):
        event.remove(self.engine, "before_cursor_execute", self._record)


# ── When a conversation began ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_conversation_began_when_it_was_made_unless_it_holds_something_older(store):
    plain = await made(store, "plain")
    assert (await row(plain)).began_at is None
    assert await began(plain) == (await row(plain)).created_at

    async with get_session_factory()() as session, session.begin():
        await session.execute(update(ThreadMetaRow).where(ThreadMetaRow.thread_id == plain).values(began_at=LONG_AGO))
    assert await began(plain) == LONG_AGO


@pytest.mark.asyncio
async def test_a_conversation_without_a_row_counts_as_old(store):
    assert await began("nowhere") == OLD


@pytest.mark.asyncio
async def test_the_record_stays_out_of_what_a_client_is_given(store):
    thread = await made(store, "launched", beginning=Beginning("launch", at=LONG_AGO))
    for record in (await store.get(thread, user_id=ANN), *await store.search(user_id=ANN)):
        assert "began_at" not in record and "began_as" not in record


@pytest.mark.asyncio
async def test_a_conversation_that_takes_its_beginning_from_a_source_begins_with_that_one(store):
    source = await made(store, "source", long_ago=True)
    for kind in ("branch", "side_chat"):
        new = await made(store, kind, beginning=Beginning(kind, source=source))
        assert ((await row(new)).began_at, (await row(new)).began_as) == (LONG_AGO, kind)
    # A branch of a branch begins where the first one did.
    again = await made(store, "again", beginning=Beginning("branch", source="branch"))
    assert await began(again) == LONG_AGO


@pytest.mark.asyncio
async def test_a_branch_of_a_conversation_without_a_row_is_old(store):
    new = await made(store, "new", beginning=Beginning("branch", source="nowhere"))
    assert (await row(new)).began_at == OLD


@pytest.mark.asyncio
async def test_a_side_chat_of_what_the_person_may_not_use_is_old(store):
    theirs = await made(store, "theirs", BEN, long_ago=True)
    for source in (theirs, "nowhere", None):
        new = await made(store, f"side-of-{source}", beginning=Beginning("side_chat", source=source))
        assert ((await row(new)).began_at, (await row(new)).began_as) == (OLD, "side_chat")


# ── Branch and side chat, by their routes ─────────────────────────────────


def client_for(store, user, checkpointer):
    app = make_authed_test_app(user_factory=lambda: user, bind_current_user=True)
    app.state.thread_store = store
    app.state.checkpointer = checkpointer
    app.state.store = InMemoryStore()
    app.state.checkpoint_channel_mode = "full"
    app.state.run_event_store = MemoryRunEventStore()
    app.state.run_manager = RunManager(store=RunRepository(get_session_factory()))
    app.include_router(threads.router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def side(parent):
    return {"deerflow_sidecar": True, **({} if parent is None else {"parent_thread_id": parent})}


@pytest.mark.asyncio
@pytest.mark.usefixtures("_stub_app_config")
async def test_a_side_chat_begins_with_its_source_and_says_nothing_about_a_source_that_is_not_the_persons(store):
    mine = await made(store, "mine", long_ago=True)
    theirs = await made(store, "theirs", BEN, long_ago=True)
    async with client_for(store, ALICE, InMemorySaver()) as client:
        answers = {}
        for name, parent in {"mine": mine, "theirs": theirs, "missing": str(uuid4()), "none": None, "list": ["mine"]}.items():
            answer = await client.post("/api/threads", json={"metadata": side(parent)})
            assert answer.status_code == 200, answer.text
            answers[name] = answer.json()
        ordinary = await client.post("/api/threads", json={"metadata": {"parent_thread_id": mine}})

    assert (await row(answers["mine"]["thread_id"])).began_at == LONG_AGO
    for name in ("theirs", "missing", "none", "list"):
        found = await row(answers[name]["thread_id"])
        assert (found.began_at, found.began_as) == (OLD, "side_chat"), name
    shape = {name: {key: value for key, value in body.items() if key not in {"thread_id", "created_at", "updated_at", "metadata"}} for name, body in answers.items()}
    assert shape["theirs"] == shape["missing"] == shape["mine"]
    assert (await row(ordinary.json()["thread_id"])).began_at is None


async def turn(checkpointer, thread_id):
    """A question and its answer, as a run leaves them."""
    config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
    for step, messages in enumerate(([HumanMessage(id="human", content="hi")], [HumanMessage(id="human", content="hi"), AIMessage(id="answer", content="hello")]), start=1):
        saved = empty_checkpoint()
        saved["id"] = str(uuid6())
        saved["channel_values"], saved["channel_versions"] = {"messages": messages}, {"messages": step}
        metadata = {"step": step, "source": "loop", "writes": {}, "parents": {}, "created_at": f"2026-07-05T00:00:0{step}+00:00"}
        config = await checkpointer.aput(config, saved, metadata, {"messages": step})


@pytest.mark.asyncio
@pytest.mark.usefixtures("_stub_app_config")
async def test_a_branch_begins_with_its_source(store, monkeypatch):
    from app.gateway import services
    from deerflow.runtime.checkpoint_state import build_state_mutation_graph

    graph = build_state_mutation_graph("branch", "full")
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_: lambda **_kwargs: graph)
    monkeypatch.setattr(threads, "_copy_branch_user_data", AsyncMock(return_value="skipped"))
    source = await made(store, "source", long_ago=True)
    checkpointer = InMemorySaver()
    await turn(checkpointer, source)
    async with client_for(store, ALICE, checkpointer) as client:
        answer = await client.post(f"/api/threads/{source}/branches", json={"message_id": "answer"})
    assert answer.status_code == 200, answer.text
    found = await row(answer.json()["thread_id"])
    assert (found.began_at, found.began_as) == (LONG_AGO, "branch")


@pytest.mark.asyncio
@pytest.mark.usefixtures("_stub_app_config")
async def test_no_route_of_a_conversation_takes_the_record_from_a_client(store):
    claims = {"began_at": "2001-01-01T00:00:00+00:00", "began_as": "launch"}
    async with client_for(store, ALICE, InMemorySaver()) as client:
        created = await client.post("/api/threads", json={**claims, "metadata": claims})
        thread_id = created.json()["thread_id"]
        assert (await client.patch(f"/api/threads/{thread_id}", json={**claims, "metadata": claims})).status_code == 200
        assert (await client.post(f"/api/threads/{thread_id}/state", json={**claims, "values": {"title": "t", **claims}})).status_code in {200, 422}
        side_chat = await client.post("/api/threads", json={**claims, "metadata": {**side(thread_id), **claims}})
    assert ((await row(thread_id)).began_at, (await row(thread_id)).began_as) == (None, None)
    assert ((await row(side_chat.json()["thread_id"])).began_at, (await row(side_chat.json()["thread_id"])).began_as) == ((await row(thread_id)).created_at, "side_chat")


# ── A conversation in which an earlier one was read ───────────────────────


def reading_config():
    return AppConfig.model_validate(
        {
            "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
            "tools": [{"name": "read_conversation", "group": "conversation", "use": "deerflow.tools.conversation:read_conversation"}],
        }
    )


async def reader_for(store, references, reading):
    from app.gateway.conversation_access import prepare_conversation_reader

    user = SimpleNamespace(id=ANN, system_role="admin")
    request = Request({"type": "http", "method": "POST", "scheme": "https", "server": ("deerflow.example", 443), "path": "/", "headers": [(b"host", b"deerflow.example")]})
    request.state.auth = AuthContext(user, ["runs:read"])
    events = MemoryRunEventStore()
    for reference in references:
        await events.put(
            thread_id=reference,
            run_id="run-1",
            category="message",
            event_type="llm.ai.response",
            content={"type": "ai", "id": f"message-{reference}", "content": "the renewal is in spring " * 2000, "additional_kwargs": {}},
            metadata={"caller": "lead_agent"},
        )
    manager = AsyncMock()
    manager.list_successful_regenerate_sources.return_value = set()
    manager.list_edit_replay_visibility.return_value = EditReplayVisibility()
    context = SimpleNamespace(event_store=events, thread_store=store)
    read, _ = prepare_conversation_reader(references, request=request, user_id=ANN, run_context=context, run_manager=manager, app_config=reading_config(), reading_thread_id=reading)
    return read


@pytest.mark.asyncio
async def test_reading_an_earlier_conversation_moves_the_beginning_back_and_never_forward(store):
    old = await made(store, "old", long_ago=True)
    newer = await made(store, "newer")
    current = await made(store, "current")
    before = await row(current)
    read = await reader_for(store, [old, newer], current)

    assert json.loads(await read(thread_id=old))["status"] == "ok"
    assert (await row(current)).began_at == LONG_AGO
    assert json.loads(await read(thread_id=newer))["status"] == "ok"
    found = await row(current)
    assert (found.began_at, found.began_as, found.updated_at) == (LONG_AGO, None, before.updated_at)


@pytest.mark.asyncio
async def test_a_source_that_is_gone_by_then_counts_as_not_recorded(store):
    reader = (await store.create(str(uuid4()), user_id=ANN))["thread_id"]
    assert await store.take_beginning_of(reader, str(uuid4())) is False
    assert (await row(reader)).began_at is None


@pytest.mark.asyncio
async def test_reading_a_later_conversation_leaves_the_record_empty(store):
    current = await made(store, "current")
    later = await made(store, "later")
    read = await reader_for(store, [later], current)
    assert json.loads(await read(thread_id=later))["status"] == "ok"
    assert (await row(current)).began_at is None


@pytest.mark.asyncio
async def test_the_rest_of_a_cut_message_is_recorded_like_a_page(store):
    old = await made(store, "old", long_ago=True)
    current = await made(store, "current")
    read = await reader_for(store, [old], current)
    assert json.loads(await read(thread_id=old, message_seq=1, offset=10))["status"] == "ok"
    assert (await row(current)).began_at == LONG_AGO


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["the write fails", "the reading conversation has no row"])
async def test_no_text_is_returned_that_could_not_be_recorded(store, failure, monkeypatch):
    old = await made(store, "old", long_ago=True)
    current = "current" if failure == "the reading conversation has no row" else await made(store, "current")
    if failure == "the write fails":
        monkeypatch.setattr(store, "take_beginning_of", AsyncMock(side_effect=RuntimeError("no database")))
    read = await reader_for(store, [old], current)
    for asked in ({"thread_id": old}, {"thread_id": old, "message_seq": 1, "offset": 10}):
        answer = await read(**asked)
        assert "spring" not in answer and json.loads(answer)["status"] == "unavailable"


@pytest.mark.asyncio
async def test_without_a_database_of_conversations_there_is_nothing_to_record():
    store = MemoryThreadMetaStore(InMemoryStore())
    await store.create("old", user_id=ANN)
    assert await store.take_beginning_of("current", "old") is True
    await store.create("new", user_id=ANN, beginning=Beginning("branch", source="old"))


async def give(tasks, task_id, *, next_run_at=None):
    fields = {"thread_id": None, "context_mode": "fresh_thread_per_run", "assistant_id": None, "title": "Weekly", "prompt": "Summarize the week"}
    await tasks.create(task_id=task_id, user_id=ANN, schedule_type="interval", schedule_spec={"every_seconds": 3600}, timezone="UTC", next_run_at=next_run_at, **fields)


# ── A conversation continued from a shared one ────────────────────────────


@pytest.fixture
def continuing(store, monkeypatch):
    """The continue route over the real stores, with the shared copy's words stood in for."""
    user = User(id=UUID(ANN), email="ann@example.com", password_hash="unused", system_role="user")
    app = make_authed_test_app(user_factory=lambda: user, bind_current_user=True, signed_in=True)
    app.include_router(continued_conversations.router)
    app.state.thread_store = store
    app.state.checkpointer = InMemorySaver()
    app.state.run_event_store = MemoryRunEventStore()
    app.state.run_manager = RunManager(store=RunRepository(get_session_factory()), event_store=app.state.run_event_store)
    app.dependency_overrides[get_config] = lambda: SimpleNamespace()
    snapshot = SimpleNamespace(answerer=AssistantAnswerer(), title="Picnic list", messages=[SimpleNamespace(type="human", content="Bring cups")], files=[])
    monkeypatch.setattr(continued_conversations, "read_snapshot", AsyncMock(return_value=snapshot))
    monkeypatch.setattr(
        continued_conversations, "build_checkpoint_state_mutation_accessor", lambda request, *, thread_id, as_node: (_RawStateAccessor(app.state.checkpointer), {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
    )
    return app


async def shared(source_id, *, removed=False):
    publications = SharedPublicationRepository(get_session_factory())
    made = await publications.record_publication(path=f"Conversations/{uuid4()}", size=1, sha256="0" * 64, published_by=BEN, from_thread_id=source_id, from_path="conversation")
    if removed:
        await publications.record_removal(publication_id=made["publication_id"], removed_by=BEN)
    return made["publication_id"]


async def continued(app, publication_id, request_id=None):
    body = {"request_id": request_id or str(uuid4()), "answerer": {"kind": "assistant"}}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        answer = await client.post(f"/api/shared-conversations/{publication_id}/continue", json=body)
    assert answer.status_code == 200, answer.text
    return answer.json()


@pytest.mark.asyncio
@pytest.mark.usefixtures("_stub_app_config")
async def test_a_continued_conversation_begins_with_what_it_took_over_and_answers_the_same_either_way(continuing, store):
    await made(store, "theirs", BEN, long_ago=True)
    await made(store, "withdrawn", BEN, long_ago=True)
    answers = []
    for publication, began in [(await shared("theirs"), LONG_AGO), (await shared("deleted-since"), OLD), (await shared("withdrawn", removed=True), OLD), (await shared(None), OLD)]:
        answer = await continued(continuing, publication)
        found = await row(answer.pop("thread_id"))
        assert (found.began_at, found.began_as) == (began, "branch"), publication
        answers.append(answer)
    assert all(answer == answers[0] for answer in answers), answers


@pytest.mark.asyncio
@pytest.mark.usefixtures("_stub_app_config")
async def test_a_continued_conversation_begins_there_from_the_moment_it_exists(continuing, store, monkeypatch):
    await made(store, "theirs", BEN, long_ago=True)
    publication, request_id = await shared("theirs"), str(uuid4())
    monkeypatch.setattr(store, "take_beginning", AsyncMock(side_effect=OSError("stopped right after it was made")))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=continuing), base_url="http://test") as client:
        answer = await client.post(f"/api/shared-conversations/{publication}/continue", json={"request_id": request_id, "answerer": {"kind": "assistant"}})
    assert answer.status_code == 503, answer.text

    found = await row(continued_conversations._stable_id("continue-shared-conversation", ANN, publication, request_id))
    assert (found.began_at, found.began_as) == (LONG_AGO, "branch")


@pytest.mark.asyncio
@pytest.mark.usefixtures("_stub_app_config")
async def test_a_conversation_made_beforehand_under_the_same_name_still_begins_with_what_it_takes_over(continuing, store):
    """The new conversation's name follows from the request, so a client can make it first."""
    await made(store, "theirs", BEN, long_ago=True)
    publication, request_id = await shared("theirs"), str(uuid4())
    thread_id = continued_conversations._stable_id("continue-shared-conversation", ANN, publication, request_id)
    await store.create(thread_id, user_id=ANN)

    assert (await continued(continuing, publication, request_id))["thread_id"] == thread_id

    found = await row(thread_id)
    assert (found.began_at, found.began_as) == (LONG_AGO, "branch")


@pytest.mark.asyncio
async def test_taking_over_a_later_conversation_never_moves_the_beginning_forward(store):
    await made(store, "older", ANN, long_ago=True)
    await made(store, "newer", BEN)
    await store.take_beginning("older", Beginning("branch", publication=await shared("newer")))
    found = await row("older")
    assert (found.began_at, found.created_at) == (None, LONG_AGO)


# ── A launch that makes its own conversation ─────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.usefixtures("_stub_app_config")
async def test_a_scheduled_launch_begins_with_the_last_change_of_its_prompt(store):
    from app.gateway.services import launch_scheduled_thread_run
    from app.scheduler import ScheduledTaskService

    request, _, _ = _make_start_run_persistence_context()
    request.app.state.thread_store = store
    request.app.state.run_manager = RunManager(store=RunRepository(get_session_factory()))
    tasks, times = ScheduledTaskRepository(get_session_factory()), ScheduledTaskRunRepository(get_session_factory())
    await give(tasks, "weekly", next_run_at=datetime.now(UTC) - timedelta(minutes=1))
    async with get_session_factory()() as session, session.begin():
        await session.execute(update(ScheduledTaskRow).values(prompt_changed_at=LONG_AGO))
    scheduler = ScheduledTaskService(task_repo=tasks, task_run_repo=times, launch_run=lambda **kwargs: launch_scheduled_thread_run(app=request.app, **kwargs), poll_interval_seconds=60, lease_seconds=120, max_concurrent_runs=1)

    ran = []

    async def fake_run_agent(*_args, **_kwargs):
        ran.append(True)

    with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", side_effect=fake_run_agent):
        launched = await scheduler.dispatch_task(await tasks.get("weekly", user_id=ANN), now=datetime.now(UTC), trigger="manual")
        assert launched["outcome"] == "launched", launched
        for _ in range(100):
            if ran:
                break
            await asyncio.sleep(0.05)
    assert ran
    found = await row(launched["thread_id"])
    assert (found.began_at, found.began_as) == (LONG_AGO, "launch")


@pytest.mark.asyncio
async def test_a_task_says_when_its_prompt_last_changed(store):
    tasks = ScheduledTaskRepository(get_session_factory())
    await give(tasks, "t")

    async def times():
        task = await tasks.get("t", user_id=ANN)
        return task["prompt_changed_at"], task["created_at"]

    changed, created = await times()
    assert changed == created
    for updates in ({"title": "Monday"}, {"standing_notes": ["short"]}, {"goal_objective": "Done"}, {"stop_condition": "Friday"}, {"prompt": "Summarize the week"}):
        await tasks.update("t", user_id=ANN, updates=updates)
        assert (await times())[0] == created, updates
    await tasks.update("t", user_id=ANN, updates={"prompt_changed_at": LONG_AGO})
    assert (await times())[0] == created
    await tasks.update("t", user_id=ANN, updates={"prompt": "Summarize the month"})
    assert (await times())[0] > created


@pytest.mark.asyncio
async def test_no_task_route_takes_the_moment_from_a_client(http, monkeypatch):  # noqa: F811
    monkeypatch.setattr(scheduled_tasks, "is_scheduler_running", lambda _request: True)
    claim = {"prompt_changed_at": "2001-01-01T00:00:00+00:00"}
    created = await http.client.post("/api/scheduled-tasks", json={**claim, "title": "Weekly", "prompt": "Summarize", "schedule_type": "interval", "schedule_spec": {"every_seconds": 3600}, "timezone": "UTC"})
    assert created.status_code == 200, created.text
    task_id = created.json()["id"]
    first = (await http.repo.get(task_id, user_id=OWNER))["prompt_changed_at"]
    assert not first.startswith("2001")
    patched = await http.client.patch(f"/api/scheduled-tasks/{task_id}", json={**claim, "title": "Monday"})
    assert patched.status_code in {200, 422}, patched.text
    for act in ("pause", "resume", "trigger"):
        await http.client.post(f"/api/scheduled-tasks/{task_id}/{act}", json=claim)
    assert (await http.repo.get(task_id, user_id=OWNER))["prompt_changed_at"] == first


# ── What it costs ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_beginning_costs_at_most_one_statement(store):
    source = await made(store, "source")
    counts = {}
    for name, beginning in {"plain": None, "launch": Beginning("launch", at=LONG_AGO), "branch": Beginning("branch", source=source), "side_chat": Beginning("side_chat", source=source)}.items():
        with Statements() as statements:
            await store.create(name, user_id=ANN, **({"beginning": beginning} if beginning else {}))
        counts[name] = len(statements.sent)
    assert counts["launch"] == counts["plain"]
    assert counts["branch"] - counts["plain"] == 1
    assert counts["side_chat"] - counts["plain"] == 1
    with Statements() as statements:
        await store.take_beginning_of("plain", source)
    assert len(statements.sent) == 1
