"""A task's text is as old as the conversation it was written in; one written in the task's form, as that change."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from _router_auth_helpers import _make_stub_user
from sqlalchemy import update
from test_gateway_services import _stub_app_config  # noqa: F401
from test_what_a_conversation_is_given_later import CARRIED, as_ann, change, dispatch, moved, task_of, write  # noqa: F401
from test_where_a_conversation_begins import ANN, LONG_AGO, Statements, made, row
from test_where_a_conversation_begins import store as store

from app.gateway import scheduled_task_access as access
from app.gateway.auth_middleware import AUTH_SOURCE_SESSION
from app.gateway.authz import AuthContext
from app.gateway.routers import scheduled_tasks as routes
from deerflow.agents.interaction_policy import RunInteractionMode, RunInteractionPolicy
from deerflow.config.app_config import AppConfig
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import TEXT_MOMENTS, ScheduledTaskRow
from deerflow.persistence.thread_meta.beginning import OLD

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_stub_app_config")]

PERMISSIONS = ["threads:read", "threads:write", "runs:create"]
# What the tool in a chat can write, under the name the tool has for it.
FROM_A_CHAT = [case for case in CARRIED if case[0] != "done_when"]
NAMES = [case[0] for case in FROM_A_CHAT]


def tasks():
    return ScheduledTaskRepository(get_session_factory())


@pytest.fixture
def tool(store, monkeypatch):
    """The task tool of one of Ann's conversations, over the real tasks."""
    user = _make_stub_user().model_copy(update={"id": UUID(ANN), "token_version": 0})
    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "scheduler": {"enabled": True, "tool_enabled": True}})
    runs = SimpleNamespace(task_ids_for_thread=AsyncMock(return_value=[]), list_by_task=AsyncMock(return_value=[]))
    service = SimpleNamespace(is_running=True)
    request = SimpleNamespace(state=SimpleNamespace(auth_source=AUTH_SOURCE_SESSION, user=user, auth=AuthContext(user, PERMISSIONS)), app=SimpleNamespace(state=SimpleNamespace(scheduled_task_service=service)))
    monkeypatch.setattr(access, "get_config", lambda: config)
    monkeypatch.setattr(access, "get_scheduled_task_repo", lambda _request: tasks())
    monkeypatch.setattr(access, "get_scheduled_task_run_repo", lambda _request: runs)
    monkeypatch.setattr(access, "get_scheduled_task_service", lambda _request: service)
    monkeypatch.setattr(access, "get_thread_store", lambda _request: store)
    monkeypatch.setattr(access, "get_local_provider", lambda: SimpleNamespace(get_user=AsyncMock(return_value=user)))
    monkeypatch.setattr(access, "resolve_route_permissions", AsyncMock(return_value=PERMISSIONS))

    async def manage(thread_id, action, **fields):
        capability = await access.prepare_scheduler_capability(
            request, user=user, thread_id=thread_id, run_id="run-1", assistant_id="lead_agent", original_user_text="Skip the archive", interaction_policy=RunInteractionPolicy(RunInteractionMode.INTERACTIVE)
        )
        answer = await capability.manage(action=action, request=fields)
        assert "error" not in answer, answer
        return answer.get("task", {}).get("id")

    return manage


async def old_chat(store, thread_id="old"):
    await made(store, thread_id, long_ago=True)
    async with get_session_factory()() as session, session.begin():
        from deerflow.persistence.thread_meta.model import ThreadMetaRow

        await session.execute(update(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread_id).values(began_at=LONG_AGO))
    return thread_id


async def began_at_launch(store, task):
    thread_id, _ = await dispatch(store, task)
    return (await row(thread_id)).began_at


async def created_in(tool, thread_id, **fields):
    return await tool(thread_id, "create", **{"title": "Weekly", "prompt": "Summarize the week", "schedule_type": "interval", "schedule_spec": {"every_seconds": 3600}, **fields})


async def moments(task):
    async with get_session_factory()() as session:
        found = await session.get(ScheduledTaskRow, task)
        return {name: value if value is None or value.tzinfo else value.replace(tzinfo=UTC) for name in TEXT_MOMENTS for value in [getattr(found, name)]}


async def chat_writes(tool, chat, task, text, words):
    if text == "standing_notes":
        await tool(chat, "note", task_id=task, note=words[0])
    else:
        await tool(chat, "update", task_id=task, **{text: words})


async def test_a_task_made_in_a_conversation_is_as_old_as_that_one_even_once_it_is_gone(store, tool):
    await old_chat(store)
    task = await created_in(tool, "old", goal_objective="Every page is current", stop_condition="the list is empty")
    await store.delete("old", user_id=ANN)

    assert await began_at_launch(store, task) == LONG_AGO


@pytest.mark.parametrize(("text", "moment", "words"), FROM_A_CHAT, ids=NAMES)
async def test_a_text_changed_in_a_conversation_begins_where_that_one_did(store, tool, text, moment, words):
    """The task was made in the form; only the one text is older afterwards."""
    await task_of("weekly")
    await old_chat(store)
    await moved("weekly", origin_thread_id="old")
    before = await moments("weekly")

    await chat_writes(tool, "old", "weekly", text, words)

    after = await moments("weekly")
    assert after[moment] == LONG_AGO
    assert {name for name in after if after[name] != before[name]} == {moment}
    assert await began_at_launch(store, "weekly") == LONG_AGO


@pytest.mark.parametrize(("text", "moment", "words"), [case for case in FROM_A_CHAT if case[0] != "standing_notes"], ids=[name for name in NAMES if name != "standing_notes"])
async def test_a_text_rewritten_in_the_form_counts_from_then_and_a_chat_can_make_it_old_again(store, tool, text, moment, words):
    await old_chat(store)
    task = await created_in(tool, "old", **{text: words})
    started = datetime.now(UTC)

    await change(task, **{text: "Written anew"})

    assert (await moments(task))[moment] >= started - timedelta(minutes=1)
    await chat_writes(tool, "old", task, text, "Written a third time")
    assert (await moments(task))[moment] == LONG_AGO


async def test_an_unchanged_text_sent_again_from_a_conversation_is_no_change(store, tool):
    await task_of("weekly")
    await old_chat(store)
    await moved("weekly", origin_thread_id="old")
    before = await moments("weekly")

    await tool("old", "update", task_id="weekly", prompt="Summarize the week")

    assert await moments("weekly") == before


async def test_a_launch_is_as_new_as_its_texts_once_all_were_written_in_the_form(store, tool):
    await old_chat(store)
    task = await created_in(tool, "old")
    started = datetime.now(UTC)
    await moved(task, created_at=started - timedelta(days=1))
    await change(task, prompt="Written anew")

    assert await began_at_launch(store, task) >= started - timedelta(minutes=1)


# ── Tasks that earlier versions stored ────────────────────────────────────


async def stored_before(task, **columns):
    """A task made a while ago: the day of making beside the prompt, at most a moment's difference beside the rest."""
    day = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
    await task_of(task, **{"created_at": day, "prompt_changed_at": day, "stop_condition": "the list is empty", "stop_condition_changed_at": None, **columns})
    return day


@pytest.mark.parametrize("stored", [None, timedelta(microseconds=40)], ids=["without a moment", "with the moment of making"])
async def test_a_task_of_an_earlier_version_follows_the_conversation_it_came_from(store, stored):
    await old_chat(store)
    day = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
    await stored_before("weekly", origin_thread_id="old", stop_condition_changed_at=None if stored is None else day + stored)

    assert await began_at_launch(store, "weekly") == LONG_AGO


async def test_a_task_whose_conversation_is_gone_without_a_record_counts_as_old(store):
    await stored_before("weekly", origin_thread_id="gone")

    assert await began_at_launch(store, "weekly") == OLD


async def test_a_task_that_came_from_no_conversation_stays_as_old_as_its_making(store):
    day = await stored_before("weekly")

    assert await began_at_launch(store, "weekly") == day


async def test_a_note_added_from_a_newer_conversation_does_not_renew_older_ones(store, tool):
    await made(store, "new")
    day = await stored_before("weekly", stop_condition=None, standing_notes=["Skip the drafts"])
    await moved("weekly", origin_thread_id="new", standing_notes_since=day)

    await tool("new", "note", task_id="weekly", note="Skip the archive")

    assert (await moments("weekly"))["standing_notes_since"] <= day


async def test_the_conversation_a_task_came_from_is_asked_once_for_a_launch(store):
    await old_chat(store)
    await stored_before("weekly", origin_thread_id="old", goal_objective="Every page is current", standing_notes=["Skip the drafts"], goal_changed_at=None, standing_notes_since=None)

    with Statements() as asked:
        await began_at_launch(store, "weekly")

    assert len([statement for statement in asked.sent if statement.startswith("SELECT threads_meta.began_at")]) == 1


# ── Nothing shows these as a time of change ───────────────────────────────


async def test_the_tasks_of_the_interface_carry_no_such_moment(store):
    await task_of("weekly")
    request = SimpleNamespace(state=SimpleNamespace())
    task = await tasks().get("weekly", user_id=ANN)

    listed = await routes._with_run_state(request, tasks(), [task])
    shown = await routes._task_response(request, tasks(), task)

    assert not TEXT_MOMENTS & {*listed[0], *shown}


async def test_a_note_of_a_form_task_is_as_old_as_the_conversation_it_was_said_in(store, tool):
    await task_of("weekly")
    await old_chat(store)
    await moved("weekly", origin_thread_id="old")
    await write("weekly", "standing_notes", ["Skip the drafts"])

    await tool("old", "note", task_id="weekly", note="Skip the archive")

    assert (await moments("weekly"))["standing_notes_since"] == LONG_AGO


async def test_a_note_leaves_notes_written_in_the_form_as_old_as_that_writing(store, tool):
    await made(store, "new")
    day = await stored_before("weekly", origin_thread_id="new", stop_condition=None)
    written = day + timedelta(days=1)
    await moved("weekly", standing_notes=["Skip the drafts"])
    await moved("weekly", standing_notes_since=written)

    await tool("new", "note", task_id="weekly", note="Skip the archive")

    assert (await moments("weekly"))["standing_notes_since"] == written


@pytest.mark.parametrize(("text", "words"), [("prompt", "Written anew"), ("stop_condition", "nothing is left")])
async def test_a_change_in_a_chat_takes_one_statement_more_than_one_in_the_form(store, text, words):
    await old_chat(store)
    sent = {}
    for name, written_in in (("form", None), ("chat", "old")):
        await task_of(name)
        with Statements() as asked:
            await tasks().update(name, user_id=ANN, updates={text: words}, written_in=written_in)
        sent[name] = asked.sent

    assert len(sent["chat"]) == len(sent["form"]) + 1


# ── A conversation that reads a task's texts ──────────────────────────────


@pytest.mark.parametrize("action", ["list", "pause"])
async def test_a_chat_that_reads_a_tasks_texts_is_as_old_as_they_are(store, tool, action):
    await made(store, "new")
    await task_of("weekly", prompt_changed_at=LONG_AGO)
    await moved("weekly", origin_thread_id="new")

    await tool("new", action, **({} if action == "list" else {"task_id": "weekly"}))

    assert (await row("new")).began_at == LONG_AGO


async def test_a_chat_that_reads_no_older_text_stays_as_it_was(store, tool):
    await made(store, "new")
    before = (await row("new")).began_at
    task = await created_in(tool, "new")

    await tool("new", "list")

    assert (await row("new")).began_at == before, task


@pytest.mark.parametrize("count", [1, 50])
async def test_a_list_asks_for_the_beginnings_of_its_tasks_chats_once(store, tool, count):
    await made(store, "new")
    for index in range(count):
        await made(store, f"chat-{index}")
        await stored_before(f"task-{index}", origin_thread_id="new")
        async with get_session_factory()() as session, session.begin():
            session.add(ScheduledTaskRunRow(id=f"run-{index}", task_id=f"task-{index}", thread_id="new", scheduled_for=LONG_AGO, trigger="scheduled", status="success", created_at=LONG_AGO))
        # Finished tasks are listed too, and none of them counts against the limit on active ones.
        await moved(f"task-{index}", origin_thread_id=f"chat-{index}", status="completed")

    with Statements() as asked:
        await tool("new", "list")

    assert len([statement for statement in asked.sent if statement.startswith("SELECT threads_meta.began_at")]) == 1


async def test_a_note_joins_older_ones_no_newer_than_the_chat_the_task_came_from(store):
    await old_chat(store)
    await made(store, "new")
    await stored_before("weekly", origin_thread_id="old", stop_condition=None, standing_notes=["Skip the drafts"])

    await tasks().append_standing_note("weekly", user_id=ANN, note="Skip the archive", written_in="new")

    assert (await moments("weekly"))["standing_notes_since"] == LONG_AGO
