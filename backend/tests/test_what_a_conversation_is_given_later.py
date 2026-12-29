"""A conversation is as old as what reaches it after it was made, and as what was there before its row.

A run brings a side chat its parent's words and a chat its task's prompt, the
tools bring files of an earlier conversation, and a row can be written for a
conversation that is older than the row.
"""

import asyncio
import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

import httpx
import pytest
from _router_auth_helpers import _make_stub_user, make_authed_test_app
from fastapi import Request
from langgraph.checkpoint.base import empty_checkpoint
from sqlalchemy import event, update
from test_gateway_services import _make_start_run_persistence_context, _stub_app_config  # noqa: F401
from test_where_a_conversation_begins import ALICE, ANN, BEN, LONG_AGO, Statements, give, made, row
from test_where_a_conversation_begins import store as store

from app.gateway import conversation_file_tools, services, unowned_chats
from app.gateway.authz import AuthContext
from app.gateway.conversation_file_upload import record_source
from app.gateway.routers import threads
from app.gateway.routers.thread_runs import RunCreateRequest
from app.scheduler import ScheduledTaskService
from deerflow.config.paths import Paths
from deerflow.config.tool_output_config import ToolOutputConfig
from deerflow.persistence.engine import get_engine, get_session_factory
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.thread_meta.beginning import OLD, Beginning
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.events.store.db import DbRunEventStore
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.user_context import reset_current_user, set_current_user

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_stub_app_config")]


@pytest.fixture(autouse=True)
def as_ann():
    """The runs here are Ann's, whose rows the tests write."""
    token = set_current_user(ALICE)
    yield
    reset_current_user(token)


def gateway(store):
    request, _, _ = _make_start_run_persistence_context()
    request.app.state.thread_store = store
    request.app.state.run_manager = RunManager(store=RunRepository(get_session_factory()))
    return request


async def saved(app, thread_id):
    """Saved state of a conversation, as an earlier release left it."""
    await app.state.checkpointer.aput({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}, empty_checkpoint(), {"source": "input", "step": 0, "writes": {}}, {})


async def said(events, thread_id):
    await events.put(
        thread_id=thread_id, run_id="run-1", category="message", event_type="llm.ai.response", content={"type": "ai", "id": f"message-{thread_id}", "content": "Blue cups", "additional_kwargs": {}}, metadata={"caller": "lead_agent"}
    )


@contextmanager
def agent_stood_in():
    """Runs are admitted as usual; instead of the agent, what it would have been given is kept."""
    given = []

    async def fake(*_args, ctx=None, **_kwargs):
        given.append(ctx)

    with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", side_effect=fake):
        yield given


async def run(request, thread_id, **body):
    with agent_stood_in() as given:
        record = await services.start_run(RunCreateRequest(input={"messages": [{"role": "user", "content": "And now?"}]}, **body), thread_id, request)
        await record.task
    # A start that could not save the conversation still reaches the agent's stand-in.
    assert given and record.error is None, record.error
    return given[0]


def signed_in(app):
    scope = {"type": "http", "method": "POST", "scheme": "https", "server": ("deerflow.example", 443), "path": "/", "query_string": b"", "headers": [(b"host", b"deerflow.example")], "app": app}
    request = Request(scope)
    request.state.user = ALICE
    request.state.auth = AuthContext(ALICE, ["runs:read"])
    return request


def side_chat_of(parent):
    return {"deerflow_sidecar": True, "parent_thread_id": parent}


# ── A side chat is sent its parent's words with every question ────────────


async def test_a_run_in_a_side_chat_takes_its_parents_beginning_again(store):
    request = gateway(store)
    await made(store, "parent")
    await made(store, "side", metadata=side_chat_of("parent"), beginning=Beginning("side_chat", source="parent"))
    await made(store, "old", long_ago=True)
    await store.take_beginning_of("parent", "old")
    assert (await row("side")).began_at != LONG_AGO

    await run(request, "side")

    found = await row("side")
    assert (found.began_at, found.began_as) == (LONG_AGO, "side_chat")


async def test_a_run_that_makes_a_side_chat_begins_it_with_its_parent(store):
    await made(store, "parent", long_ago=True)
    await run(gateway(store), "side", metadata=side_chat_of("parent"))

    found = await row("side")
    assert (found.began_at, found.began_as) == (LONG_AGO, "side_chat")


async def test_a_run_in_a_side_chat_of_another_persons_conversation_finds_it_old(store):
    await made(store, "theirs", BEN)
    await made(store, "side", metadata=side_chat_of("theirs"))

    await run(gateway(store), "side")

    assert (await row("side")).began_at == OLD


async def test_a_run_in_an_ordinary_conversation_records_nothing(store, monkeypatch):
    taken = AsyncMock(wraps=store.take_beginning)
    monkeypatch.setattr(store, "take_beginning", taken)
    request = gateway(store)
    await made(store, "chat")

    await run(request, "chat")
    await run(request, "new-chat")

    taken.assert_not_awaited()
    assert [(await row(chat)).began_at for chat in ("chat", "new-chat")] == [None, None]


async def test_taking_the_parents_beginning_costs_two_statements(store):
    await made(store, "parent", long_ago=True)
    await made(store, "side")

    with Statements() as taking:
        await store.take_beginning("side", Beginning("side_chat", source="parent"), user_id=ANN)

    assert len(taking.sent) == 2, taking.sent


# ── A row written for a conversation that was there before it ─────────────


@pytest.mark.parametrize("left", ["saved state", "a reply"])
async def test_a_run_that_writes_the_row_of_an_earlier_conversation_finds_it_old(store, left):
    request = gateway(store)
    if left == "a reply":
        await said(request.app.state.run_event_store, "earlier")
    else:
        await saved(request.app, "earlier")

    await run(request, "earlier")

    assert (await row("earlier")).began_at == OLD


async def test_entering_the_person_of_a_conversation_without_a_row_writes_it_as_old(store):
    request = gateway(store)
    await saved(request.app, "earlier")

    assert await unowned_chats._enter(request.app, store, None, ANN, "earlier")

    assert (await row("earlier")).began_at == OLD


async def test_giving_an_owner_to_a_conversation_without_a_row_writes_it_as_old(store, tmp_path, monkeypatch):
    from app.gateway.ownerless_chats import assign

    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    request = gateway(store)
    request.app.state.run_store = RunRepository(get_session_factory())
    async with get_session_factory()() as session, session.begin():
        session.add(UserRow(id=ANN, email="ann@example.com", password_hash="unused"))
    await saved(request.app, "earlier")

    await assign(request.app, get_session_factory(), "earlier", ANN)

    assert (await row("earlier")).began_at == OLD


async def test_copying_old_saved_words_into_the_reply_record_writes_the_row_as_old(store, monkeypatch):
    request = gateway(store)
    sf = get_session_factory()
    request.app.state.run_event_store = DbRunEventStore(sf)
    request.app.state.run_manager = RunManager(store=RunRepository(sf), event_store=request.app.state.run_event_store)
    await saved(request.app, "earlier")
    words = SimpleNamespace(values={"messages": [{"type": "human", "id": "one", "content": "Bring cups"}]})
    monkeypatch.setattr(services, "abuild_checkpoint_state_accessor", AsyncMock(return_value=(SimpleNamespace(aget=AsyncMock(return_value=words)), {})))

    await services.ensure_checkpoint_history_seeded(request, thread_id="earlier", assistant_id=None)

    assert (await row("earlier")).began_at == OLD


async def test_a_goal_set_on_an_earlier_conversation_writes_its_row_as_old(store):
    request = gateway(store)
    await saved(request.app, "earlier")

    await threads._ensure_thread_for_goal("earlier", request)
    await threads._ensure_thread_for_goal("new", request)

    assert [(await row(chat)).began_at for chat in ("earlier", "new")] == [OLD, None]


async def test_making_a_conversation_under_the_name_of_an_earlier_one_finds_it_old(store, monkeypatch):
    """Without sign-in nothing is entered beforehand: the route itself writes the row."""
    monkeypatch.setattr(unowned_chats, "is_auth_disabled", lambda: True)
    app = make_authed_test_app(user_factory=lambda: ALICE)
    app.include_router(threads.router)
    state = gateway(store).app.state
    for name in ("thread_store", "checkpointer", "run_manager", "run_event_store", "store"):
        setattr(app.state, name, getattr(state, name))
    await saved(app, "earlier")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for name in ("earlier", "new"):
            answer = await client.post("/api/threads", json={"thread_id": name})
            assert answer.status_code == 200, answer.text

    assert [(await row(chat)).began_at for chat in ("earlier", "new")] == [OLD, None]


# ── Files of an earlier conversation ──────────────────────────────────────

OUTPUT = "/mnt/user-data/outputs/notes.txt"


@pytest.fixture
def files(store, tmp_path, monkeypatch):
    """The file tools of a chat that was given an earlier one as a reference."""
    from app.gateway import conversation_file_import as imports
    from app.gateway.routers import uploads

    user = _make_stub_user().model_copy(update={"id": UUID(ANN), "token_version": 7})
    app = make_authed_test_app(user_factory=lambda: user)
    record = {"thread_id": "earlier", "run_id": "answer", "status": "success", "user_id": ANN}
    app.state.thread_store = store
    app.state.run_store = SimpleNamespace(get=AsyncMock(return_value=record), list_by_thread=AsyncMock(return_value=[{**record, "created_at": "2026-01-02T00:00:00Z"}]))
    app.state.run_event_store = SimpleNamespace(list_events=AsyncMock(return_value=[{"content": {"presented_files": [OUTPUT]}}]))
    app.state.run_manager = SimpleNamespace(list_by_thread=AsyncMock(return_value=[SimpleNamespace(**record, created_at="2026-01-02T00:00:00Z", operation_kind="run")]))
    paths = Paths(base_dir=tmp_path / "home")
    monkeypatch.setattr(imports, "get_paths", lambda: paths)
    destination = tmp_path / "uploads"
    destination.mkdir()
    monkeypatch.setattr(uploads, "ensure_uploads_dir", lambda *args, **kwargs: destination)
    monkeypatch.setattr(uploads, "get_sandbox_provider", lambda: None)
    monkeypatch.setattr(uploads, "_uses_thread_data_mounts", lambda provider: True)
    output = paths.sandbox_outputs_dir("earlier", user_id=ANN)
    output.mkdir(parents=True)
    (output / "notes.txt").write_bytes(b"meeting notes")
    monkeypatch.setattr(conversation_file_tools, "get_local_provider", lambda: SimpleNamespace(get_user=AsyncMock(return_value=user)))
    monkeypatch.setattr(conversation_file_tools, "resolve_route_permissions", AsyncMock(return_value=["threads:read", "threads:write", "runs:read"]))
    monkeypatch.setattr(conversation_file_tools, "account_refusal", lambda user: None)

    async def bind():
        await made(store, "earlier", long_ago=True)
        await made(store, "later")
        request = Request({"type": "http", "app": app, "state": {}, "method": "POST", "headers": [], "path": "/", "query_string": b""})
        request.state.user, request.state.auth_source = user, "session"
        request.state.auth = AuthContext(user, ["threads:read", "threads:write", "runs:read"])
        return await conversation_file_tools.bind_conversation_files(
            request=request,
            source_ids=("earlier",),
            reader=lambda: None,
            destination=await store.get("later", user_id=ANN),
            run=SimpleNamespace(user_id=ANN, thread_id="later", abort_event=asyncio.Event(), status="running"),
            config=SimpleNamespace(uploads=SimpleNamespace(auto_convert_documents=False), tool_output=ToolOutputConfig()),
        )

    return SimpleNamespace(bind=bind, destination=destination)


USES = {
    "list": lambda access: access.list_files(thread_id="earlier"),
    "import": lambda access: access.import_file(thread_id="earlier", run_id="answer", path=OUTPUT),
}


@pytest.mark.parametrize("use", USES)
async def test_a_file_tool_that_reaches_an_earlier_conversation_records_it_first(files, use):
    access = await files.bind()

    assert await USES[use](access) is not None

    assert (await row("later")).began_at == LONG_AGO


@pytest.mark.parametrize("use", USES)
async def test_a_file_tool_gives_nothing_it_could_not_record(files, store, monkeypatch, use):
    access = await files.bind()
    monkeypatch.setattr(store, "take_beginning_of", AsyncMock(return_value=False))

    assert await USES[use](access) is None

    assert not list(files.destination.iterdir())


# ── References of a run ───────────────────────────────────────────────────


async def test_what_an_interactive_run_reads_is_recorded_in_its_own_conversation(store, monkeypatch):
    monkeypatch.setattr("app.gateway.conversation_access.conversation_references_enabled", lambda config: True)
    state = gateway(store).app
    await made(store, "earlier", long_ago=True)
    await made(store, "now")
    await said(state.state.run_event_store, "earlier")

    given = await run(signed_in(state), "now", conversation_references=["earlier"])
    assert json.loads(await given.conversation_reader(thread_id="earlier"))["status"] == "ok"

    assert (await row("now")).began_at == LONG_AGO


# ── A task's words ────────────────────────────────────────────────────────


async def dispatch(store, task, *, previous=None):
    """One occurrence of the task, started by the scheduler; what its agent would have been given."""
    request = gateway(store)
    times = ScheduledTaskRunRepository(get_session_factory())
    if previous is not None:
        times.previous_occurrence = AsyncMock(return_value={"thread_id": previous})
        await said(request.app.state.run_event_store, previous)
    tasks = ScheduledTaskRepository(get_session_factory())
    scheduler = ScheduledTaskService(task_repo=tasks, task_run_repo=times, launch_run=lambda **kwargs: services.launch_scheduled_thread_run(app=request.app, **kwargs), poll_interval_seconds=60, lease_seconds=120, max_concurrent_runs=1)
    with agent_stood_in() as given:
        launched = await scheduler.dispatch_task(await tasks.get(task, user_id=ANN), now=datetime.now(UTC), trigger="manual")
        assert launched["outcome"] == "launched", launched
        for _ in range(200):
            if given:
                break
            await asyncio.sleep(0.05)
    return launched["thread_id"], given[0]


async def task_of(task, **columns):
    await give(ScheduledTaskRepository(get_session_factory()), task, next_run_at=datetime.now(UTC) - timedelta(minutes=1))
    async with get_session_factory()() as session, session.begin():
        await session.execute(update(ScheduledTaskRow).where(ScheduledTaskRow.id == task).values(**columns))


async def test_a_task_written_without_the_moment_counts_from_when_it_was_made(store):
    await task_of("weekly", prompt_changed_at=None, created_at=LONG_AGO)

    thread_id, _ = await dispatch(store, "weekly")

    assert (await row(thread_id)).began_at == LONG_AGO


async def test_a_task_that_runs_in_an_existing_chat_brings_its_words_age(store):
    await made(store, "chat")
    await task_of("weekly", context_mode="reuse_thread", thread_id="chat", prompt_changed_at=LONG_AGO)

    await dispatch(store, "weekly")

    found = await row("chat")
    assert (found.began_at, found.began_as) == (LONG_AGO, None)


async def test_a_task_younger_than_the_chat_it_runs_in_records_nothing(store, monkeypatch):
    await made(store, "chat", long_ago=True)
    await task_of("weekly", context_mode="reuse_thread", thread_id="chat")
    taken = AsyncMock(wraps=store.take_beginning)
    monkeypatch.setattr(store, "take_beginning", taken)

    await dispatch(store, "weekly")

    taken.assert_not_awaited()


async def test_what_a_scheduled_run_reads_of_the_one_before_is_recorded_in_its_own_conversation(store, monkeypatch):
    monkeypatch.setattr(services, "get_local_provider", lambda: SimpleNamespace(get_user=AsyncMock(return_value=ALICE)))
    monkeypatch.setattr("app.gateway.auth.mode.owner_is_refused", AsyncMock(return_value=None))
    monkeypatch.setattr("app.gateway.conversation_access.conversation_references_enabled", lambda config: True)
    earlier = await made(store, "earlier", long_ago=True)
    await task_of("weekly")

    thread_id, given = await dispatch(store, "weekly", previous=earlier)
    assert (await row(thread_id)).began_at != LONG_AGO
    assert json.loads(await given.conversation_reader(thread_id=earlier))["status"] == "ok"

    assert (await row(thread_id)).began_at == LONG_AGO


# ── Every text that a launch carries has its age ──────────────────────────

# The task's column for a text, the moment kept beside it, and a text.
CARRIED = (
    ("goal_objective", "goal_changed_at", "Every page is current"),
    ("stop_condition", "stop_condition_changed_at", "the list is empty"),
    ("standing_notes", "standing_notes_since", ["Skip the archive"]),
    ("done_when", "done_when_changed_at", "The list is sent"),
)
TEXTS = [text for text, _moment, _words in CARRIED]


async def change(task, **updates):
    assert await ScheduledTaskRepository(get_session_factory()).update(task, user_id=ANN, updates=updates)


async def write(task, text, words):
    """The text, written as the product writes it."""
    tasks = ScheduledTaskRepository(get_session_factory())
    if text == "standing_notes":
        for note in words:
            assert await tasks.append_standing_note(task, user_id=ANN, note=note)
    else:
        await change(task, **{text: words})


async def moved(task, **columns):
    async with get_session_factory()() as session, session.begin():
        await session.execute(update(ScheduledTaskRow).where(ScheduledTaskRow.id == task).values(**columns))


@pytest.mark.parametrize(("text", "moment", "words"), CARRIED, ids=TEXTS)
async def test_a_launch_begins_with_the_oldest_text_that_it_carries(store, text, moment, words):
    await task_of("weekly")
    await write("weekly", text, words)
    await moved("weekly", **{moment: LONG_AGO})

    thread_id, _ = await dispatch(store, "weekly")

    found = await row(thread_id)
    assert (found.began_at, found.began_as) == (LONG_AGO, "launch")


@pytest.mark.parametrize(("text", "moment", "words"), CARRIED, ids=TEXTS)
async def test_the_text_of_an_existing_task_counts_from_when_the_task_was_made(store, text, moment, words):
    await task_of("weekly")
    await write("weekly", text, words)
    # As the upgrade leaves it: no moment beside the text, and the prompt changed since.
    await moved("weekly", created_at=LONG_AGO, **{moment: None})

    thread_id, _ = await dispatch(store, "weekly")

    assert (await row(thread_id)).began_at == LONG_AGO


@pytest.mark.parametrize(("text", "moment", "words"), CARRIED, ids=TEXTS)
async def test_a_text_added_later_counts_from_then(store, text, moment, words):
    await task_of("weekly", created_at=LONG_AGO)
    before = datetime.now(UTC)
    await write("weekly", text, words)

    thread_id, _ = await dispatch(store, "weekly")

    assert (await row(thread_id)).began_at >= before - timedelta(minutes=5)
    assert (await row(thread_id)).began_at != LONG_AGO


@pytest.mark.parametrize(("text", "moment", "words"), [case for case in CARRIED if case[0] != "standing_notes"], ids=[text for text in TEXTS if text != "standing_notes"])
async def test_a_text_that_was_taken_away_does_not_count(store, text, moment, words):
    await task_of("weekly")
    await write("weekly", text, words)
    await change("weekly", **{text: None})
    await moved("weekly", **{moment: LONG_AGO})

    thread_id, _ = await dispatch(store, "weekly")

    assert (await row(thread_id)).began_at > LONG_AGO


@pytest.mark.parametrize(("text", "moment", "words"), CARRIED, ids=TEXTS)
async def test_saving_a_text_unchanged_is_no_change_and_no_client_moves_its_moment(store, text, moment, words):
    await task_of("weekly")
    await write("weekly", text, words)
    await moved("weekly", **{moment: LONG_AGO})

    if text != "standing_notes":
        await change("weekly", **{text: words})
    await change("weekly", **{moment: datetime.now(UTC)})
    await change("weekly", **{moment: None})

    async with get_session_factory()() as session:
        found = getattr(await session.get(ScheduledTaskRow, "weekly"), moment)
    assert found.replace(tzinfo=UTC) == LONG_AGO


async def test_a_later_note_leaves_the_notes_as_old_as_the_first_one(store):
    await task_of("weekly")
    await write("weekly", "standing_notes", ["Skip the archive"])
    await moved("weekly", standing_notes_since=LONG_AGO)
    await write("weekly", "standing_notes", ["And the drafts"])

    thread_id, _ = await dispatch(store, "weekly")

    assert (await row(thread_id)).began_at == LONG_AGO


async def test_a_task_in_an_existing_chat_brings_the_age_of_its_oldest_text(store):
    await made(store, "chat")
    await task_of("weekly", context_mode="reuse_thread", thread_id="chat")
    await write("weekly", "standing_notes", ["Skip the archive"])
    await moved("weekly", standing_notes_since=LONG_AGO)

    await dispatch(store, "weekly")

    assert (await row("chat")).began_at == LONG_AGO


# ── Writing only what changes, and never past a failure ───────────────────


@contextmanager
def rows_changed():
    """How many conversation rows each update of them wrote."""
    counts = []

    def keep(_connection, cursor, statement, *_args):
        if statement.startswith("UPDATE threads_meta"):
            counts.append(cursor.rowcount)

    engine = get_engine().sync_engine
    event.listen(engine, "after_cursor_execute", keep)
    try:
        yield counts
    finally:
        event.remove(engine, "after_cursor_execute", keep)


async def test_taking_a_beginning_that_changes_nothing_writes_nothing(store):
    await made(store, "chat")
    with rows_changed() as counts:
        await store.take_beginning("chat", Beginning(None, at=datetime.now(UTC) + timedelta(days=1)))
    assert counts == [0]
    before = await row("chat")

    with rows_changed() as counts:
        await store.take_beginning("chat", Beginning(None, at=LONG_AGO))
    assert counts == [1]
    after = await row("chat")
    assert (after.began_at, after.updated_at) == (LONG_AGO, before.updated_at)

    with rows_changed() as counts:
        await store.take_beginning("chat", Beginning(None, at=LONG_AGO))
        await store.take_beginning("chat", Beginning("side_chat", at=LONG_AGO))
        await store.take_beginning("chat", Beginning("side_chat", at=LONG_AGO))
    assert counts == [0, 1, 0]
    assert (await row("chat")).began_as == "side_chat"


async def test_a_run_is_not_admitted_past_a_beginning_that_cannot_be_written(store, monkeypatch):
    await made(store, "chat")
    await task_of("weekly", context_mode="reuse_thread", thread_id="chat", prompt_changed_at=LONG_AGO)
    monkeypatch.setattr(store, "take_beginning", AsyncMock(side_effect=OSError("disk")))

    with pytest.raises(OSError):
        await services._take_what_it_now_holds(store, await store.get("chat", user_id=ANN), LONG_AGO.isoformat())


@pytest.mark.parametrize("saved_before", [False, True])
async def test_a_goal_reads_the_saved_state_once(store, saved_before):
    request = gateway(store)
    if saved_before:
        await saved(request.app, "chat")
    reads = AsyncMock(side_effect=request.app.state.checkpointer.aget_tuple)
    with patch.object(request.app.state.checkpointer, "aget_tuple", reads):
        await threads._ensure_thread_for_goal("chat", request)

    assert reads.await_count == 1
    assert await request.app.state.checkpointer.aget_tuple({"configurable": {"thread_id": "chat", "checkpoint_ns": ""}}) is not None


async def test_a_copy_from_a_conversation_without_a_row_is_old(store):
    await made(store, "chat")

    await record_source(signed_in(gateway(store).app), "chat", SimpleNamespace(thread_id="gone"))

    assert (await row("chat")).began_at == OLD
