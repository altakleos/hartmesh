"""An assignment may say only what to do: nothing stands in place of the empty "Done when".

Open only here, by ``open_gate``. What the closed release answers stands in
``test_synth_tasks_closed``.
"""

import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from _storage_spaces_test_support import ALICE, operation
from _telegram_repository_test_support import db as db
from pydantic import ValidationError
from sqlalchemy import select
from test_agent_instances import instances as instances
from test_agent_instances import request_app
from test_agent_work_records import work as work
from test_telegram_assignment_cards import card
from test_telegram_assignment_prompt_inputs import accept_reply
from test_telegram_work_actions import actions as actions
from test_telegram_work_interaction_delivery import guard_for, selected
from test_telegram_work_management_cards import source as edit_card
from test_telegram_work_management_editing import editing
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_telegram_work_views import HELD, record
from test_work_attention_pages import work_pages as work_pages
from test_work_execution import activation, run_record
from test_work_execution import execution as execution

from app.telegram_bots.assign import ASSIGN_SYSTEM, DraftAssignment, draft_assignment
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.work_contract import DelegateWork, WorkCommand
from deerflow.agent_instances.work_execution_contract import ReportWork
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.telegram_bots.model import TelegramActRow

HEADINGS = ("Done when", "完成标准")


async def add_task_tables(sessions):
    """With the gate open the lists ask which assignments were made for a set time."""
    async with sessions.kw["bind"].begin() as connection:
        for model in (ScheduledTaskRow, ScheduledTaskRunRow, ScheduledTaskPieceRow):
            await connection.run_sync(model.__table__.create, checkfirst=True)


@pytest.fixture(autouse=True)
def open_gate(monkeypatch):
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)


def text_of(view):
    return "".join(part["visible_text"] for part in view.parts)


@pytest.mark.asyncio
async def test_it_is_made_read_and_changed_with_an_empty_finish_line(work, monkeypatch):
    from app.gateway.routers import agent_instances as routes
    from app.gateway.routers.agent_work import router

    service, instance, sf = work
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    app = request_app(service.agents, actor=ALICE)
    app.include_router(router)
    base = f"/api/agent-instances/{instance.id}/work"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        body = {"operation_id": operation(), "objective": "Sort the letters", "success_criteria": " \n "}
        made = await client.post(base, json=body)
        assert made.status_code == 201 and made.json()["success_criteria"] == ""
        # The same request again finds what it made.
        assert (await client.post(base, json=body)).json() == made.json()
        path = f"{base}/{made.json()['id']}"

        async def change(**changes):
            shown = (await client.get(path)).json()
            answer = await client.post(f"{path}/commands", json={"operation_id": operation(), "action": "edit", "expected_revision": shown["revision"], "expected_assignment_revision": shown["assignment_revision"], **changes})
            assert answer.status_code == 200, answer.text
            return answer.json()

        assert (await change(objective="Sort all letters"))["success_criteria"] == ""
        assert (await change(success_criteria="Each lies in its tray"))["success_criteria"] == "Each lies in its tray"
        assert (await change(success_criteria=""))["success_criteria"] == ""
        assert (await client.get(path)).json()["success_criteria"] == ""
        for refused in ({"success_criteria": None}, {"success_criteria": 7}, {"success_criteria": "x" * 4097}, {}):
            assert (await client.post(base, json={"operation_id": operation(), "objective": "Sort", **refused})).status_code == 422
        for objective in ("", " "):
            assert (await client.post(base, json={**body, "operation_id": operation(), "objective": objective})).status_code == 422
    async with sf() as session:
        assert list(await session.scalars(select(AgentWorkRow.success_criteria))) == [""]


@pytest.mark.asyncio
async def test_the_synth_reads_the_words_alone_and_is_not_told_of_an_empty_field(execution):
    service, admitted, row, _sf = execution
    row = await service.work.command(
        actor=ALICE,
        instance_id=admitted.instance.id,
        work_id=row["id"],
        request=WorkCommand(operation_id=operation(), expected_revision=1, expected_assignment_revision=1, action="edit", success_criteria=""),
    )
    scope = await service.reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
    running = replace(admitted, work=scope)
    await scope.bind(running, run_record(admitted, scope), admitted.thread_incarnation)
    told = (await service.context(running, scope))["work"]
    assert told["objective"] == "Review the deployment guide" and "success_criteria" not in told
    said = await service.report(running, scope, ReportWork(operation_id=operation(), expected_revision=told["revision"], action="progress", statement="Reading"))
    assert said["progress"] == "Reading" and "success_criteria" not in said
    # The people who may see the assignment read its record as it is.
    assert (await service.work.get(actor=ALICE, instance_id=admitted.instance.id, work_id=row["id"]))["success_criteria"] == ""


@pytest.mark.asyncio
async def test_the_synth_goes_on_reading_a_finish_line_that_is_there(execution):
    service, admitted, row, _sf = execution
    scope = await service.reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
    await scope.bind(admitted, run_record(admitted, scope), admitted.thread_incarnation)
    assert (await service.context(replace(admitted, work=scope), scope))["work"]["success_criteria"] == "Explain the verified gaps"


@pytest.mark.parametrize("criteria", [None, "", " "])
def test_a_synth_that_derives_work_still_says_when_it_is_done(criteria):
    with pytest.raises(ValidationError):
        ReportWork(operation_id=operation(), expected_revision=1, action="derive", statement="Check the rest", success_criteria=criteria)


@pytest.mark.parametrize("locale", ["en", "zh-CN"])
def test_telegram_shows_no_heading_for_it(locale):
    from app.telegram_bots.assignment_cards import present_assignment
    from app.telegram_bots.assignment_typing import present_prompt
    from app.telegram_bots.work_management_cards import present_management
    from app.telegram_bots.work_views import present_work_detail

    basis = {"locale": locale}
    question = replace(edit_card(criteria=""), key="management.prompt", work={"intent": {"purpose": "work_edit"}, "preview": {"draft": edit_card(criteria="").work["draft"], "words": None, "due": None, "due_note": False}})
    detail = present_work_detail(record(success_criteria=""), owner_id="owner", permissions="owner", held=HELD, locale=locale, person="Kim", date="2026-01-02")
    for view in (present_assignment(card(criteria=""), basis, SimpleNamespace()), present_management(edit_card(criteria=""), basis, SimpleNamespace()), present_prompt(question, basis), detail):
        shown = text_of(view)
        assert not any(heading in shown for heading in HEADINGS)
        assert all(line.strip() for line in shown.split("\n\n")[0].split("\n"))
    assert "Review the guide" in text_of(present_management(edit_card(criteria=""), basis, SimpleNamespace()))


async def clear_finish_line(e):
    shown = await e.human.work.get(actor=e.actor, instance_id=e.instance.id, work_id=e.work["id"])
    return await e.human.work.command(
        actor=e.actor,
        instance_id=e.instance.id,
        work_id=e.work["id"],
        request=WorkCommand(operation_id=operation(), expected_revision=shown["revision"], expected_assignment_revision=shown["assignment_revision"], action="edit", success_criteria=""),
    )


@pytest.mark.asyncio
async def test_a_change_in_telegram_keeps_the_finish_line_empty(actions):
    from app.telegram_bots.work_edit_drafts import WorkEditDrafts

    e = actions
    await clear_finish_line(e)
    same = await WorkEditDrafts(e.acts).create(e.link, operation_id=operation(), work_id=e.work["id"])
    assert same.body["draft"]["success_criteria"] == same.body["original"]["success_criteria"] == ""
    draft = await WorkEditDrafts(e.acts).create(e.link, operation_id=operation(), work_id=e.work["id"], draft=DraftAssignment(objective="Review the whole guide", success_criteria=""))
    assert (await e.acts.edit(e.link, draft.id, operation_id=operation())).state == "done"
    now = await e.human.work.get(actor=e.actor, instance_id=e.instance.id, work_id=e.work["id"])
    assert (now["objective"], now["success_criteria"]) == ("Review the whole guide", "")


@pytest.mark.asyncio
async def test_words_typed_in_telegram_change_an_assignment_without_a_finish_line(work_delivery, monkeypatch):
    e = work_delivery
    await add_task_tables(e.db.sessions)
    await clear_finish_line(e)
    cards, edits, parent_id, _edit = await editing(e)
    monkeypatch.setattr("app.telegram_bots.assign.get_app_config", lambda: e.live.config)
    monkeypatch.setattr("app.telegram_bots.assign.run_oneshot_llm", AsyncMock(return_value=json.dumps({"objective": "Review the expanded guide", "success_criteria": ""})))
    incoming = await accept_reply(e, 6302, "Include the additional chapter", 6301)
    assert await edits.answer(e.link, incoming, guard=await guard_for(e)) == parent_id
    e.identity = parent_id
    e.clock.advance(10)
    e.channel.bot.request.enqueue("editMessageText", body={"ok": True, "result": {"message_id": 6103, "date": 1, "chat": {"id": e.link.chat_id, "type": "private"}, "text": "Corrected draft"}})
    assert await e.sender.tick() == 1
    await e.sender.drain()
    [shown] = [call.parameters["text"] for call in e.channel.bot.request.calls if call.endpoint == "editMessageText" and "Review the expanded guide" in call.parameters.get("text", "")]
    assert "Done when" not in shown
    save = await selected(e, "work_change_save")
    act = await cards.confirm(e.link, save.id, chat_id=e.link.chat_id, message_id=save.message_id, message_thread_id=None, guard=await guard_for(e))
    assert (await e.acts.check(act.id)).state == "done"
    async with e.db.sessions() as reader:
        assert (await reader.get(TelegramActRow, act.id)).body["success_criteria"] == ""
    now = await e.human.work.get(actor=e.actor, instance_id=e.instance.id, work_id=e.work["id"])
    assert (now["objective"], now["success_criteria"]) == ("Review the expanded guide", "")


@pytest.mark.asyncio
@pytest.mark.parametrize("before,kept", [(None, False), ("List the gaps", False), ("", True)], ids=["a new assignment", "one that has a finish line", "one that has none"])
async def test_a_telegram_draft_is_without_a_finish_line_only_where_there_was_none(monkeypatch, before, kept):
    import app.telegram_bots.assign as extraction
    from app.telegram_bots.config import TelegramBotsConfig

    model = AsyncMock(return_value=json.dumps({"objective": "Review the guide", "success_criteria": ""}))
    monkeypatch.setattr(extraction, "get_app_config", lambda: SimpleNamespace())
    monkeypatch.setattr(extraction, "run_oneshot_llm", model)
    previous = DraftAssignment(objective="Review it", success_criteria=before) if before is not None else None
    draft = await draft_assignment("Review the guide", agent_name="Maya", settings=SimpleNamespace(timezone="UTC", locale="en"), config=TelegramBotsConfig(), previous=previous, now=datetime(2026, 1, 2, tzinfo=UTC))
    # Without one, the released question for it follows.
    assert (draft is not None) is kept
    told = model.await_args.kwargs["system_instruction"]
    assert told.startswith(ASSIGN_SYSTEM) and (told != ASSIGN_SYSTEM) is kept


def test_closed_an_empty_finish_line_is_refused_everywhere(monkeypatch):
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    for made in (
        lambda: DelegateWork(operation_id=operation(), objective="Review", success_criteria=""),
        lambda: WorkCommand(operation_id=operation(), expected_revision=1, expected_assignment_revision=1, action="edit", success_criteria=" "),
        lambda: DraftAssignment(objective="Review", success_criteria=""),
    ):
        with pytest.raises(ValidationError):
            made()
