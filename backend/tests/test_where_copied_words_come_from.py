"""Words that a form takes over from a task, an assignment or a suggestion keep their age."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from _storage_spaces_test_support import ALICE, operation
from pydantic import ValidationError
from sqlalchemy import update
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_assistant_task_words import make
from test_assistant_task_words import page as page
from test_assistant_task_words import stores as stores
from test_synth_worker import company as company
from test_synth_worker import open_tasks as open_tasks
from test_timed_task_acts import TASKS
from test_timed_task_acts import ask as ask
from test_what_a_conversation_is_given_later import moved, task_of
from test_where_a_conversation_begins import ANN, LONG_AGO, made
from test_where_a_conversation_begins import store as store
from test_where_a_synths_conversation_begins import at, move
from test_work_execution import activation, run_record
from test_work_execution import execution as execution

from deerflow.agent_instances import words_from, work_files
from deerflow.agent_instances.work_contract import DelegateWork, WordsFrom
from deerflow.agent_instances.work_execution_contract import ReportWork
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.scheduled_task_details.model import NewTaskDetails, ScheduledTaskDetailsRow
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.thread_meta.beginning import OLD
from deerflow.persistence.thread_meta.model import ThreadMetaRow

pytestmark = pytest.mark.asyncio


async def copy(words_from, *, prompt="Summarize the week", done_when=None, task_id="copy"):
    """A task made on the page from one that is there, and its two moments."""
    started = datetime.now(UTC) - timedelta(minutes=1)
    repo = ScheduledTaskRepository(get_session_factory())
    details = None if done_when is None else NewTaskDetails(given_by=ANN, own_name=False, done_when=done_when)
    await repo.create(
        task_id=task_id,
        user_id=ANN,
        thread_id=None,
        context_mode="fresh_thread_per_run",
        assistant_id=None,
        title="Copy",
        prompt=prompt,
        schedule_type="once",
        schedule_spec={},
        timezone="UTC",
        next_run_at=None,
        details=details,
        words_from=words_from,
    )
    async with get_session_factory()() as session:
        row = await session.get(ScheduledTaskRow, task_id)
    return ["new" if moment and moment >= started else moment for moment in (at(row.prompt_changed_at), at(row.done_when_changed_at))]


async def source(**columns):
    await task_of("source", **{"prompt_changed_at": LONG_AGO, **columns})


async def done_of(task, words, since):
    async with get_session_factory()() as session, session.begin():
        session.add(ScheduledTaskDetailsRow(task_id=task, given_by=ANN, own_name=False, done_when=words, given_at=LONG_AGO, results_from=LONG_AGO))
    await moved(task, done_when_changed_at=since)


async def test_a_text_sent_as_it_was_keeps_its_age_and_a_changed_one_does_not(store):
    await source()
    await done_of("source", "Sent", LONG_AGO)

    assert await copy(WordsFrom(task_id="source"), done_when="Sent and filed") == [LONG_AGO, "new"]


async def test_a_changed_text_counts_from_the_saving(store):
    await source()
    await done_of("source", "Sent", LONG_AGO)

    assert await copy(WordsFrom(task_id="source", unaltered=["done"]), prompt="Summarize the month", done_when="Sent") == ["new", LONG_AGO]


async def test_a_task_set_up_in_a_chat_hands_on_that_chats_age(store):
    await made(store, "old", long_ago=True)
    async with get_session_factory()() as session, session.begin():
        await session.execute(update(ThreadMetaRow).values(began_at=LONG_AGO))
    day = datetime(2026, 9, 1, tzinfo=UTC)
    await source(created_at=day, prompt_changed_at=day, origin_thread_id="old")

    assert await copy(WordsFrom(task_id="source")) == [LONG_AGO, None]


async def test_a_source_changed_since_the_copy_was_taken_counts_as_old_for_what_is_said_unaltered(store):
    await source()
    await done_of("source", "Sent", LONG_AGO)

    assert await copy(WordsFrom(task_id="source", unaltered=["words"]), prompt="As it was before", done_when="Anew") == [OLD, "new"]


async def test_a_form_that_trims_a_stored_text_has_not_altered_it(store):
    await source(prompt="Summarize the week\n")

    assert await copy(WordsFrom(task_id="source", unaltered=["words"])) == [LONG_AGO, None]
    assert (await copy(WordsFrom(task_id="source"), prompt="Summarize the week ", task_id="second"))[0] == LONG_AGO


@pytest.mark.parametrize("owner", [None, "somebody-else"], ids=["gone", "another person's"])
async def test_a_source_that_cannot_be_read_counts_as_old_for_what_is_said_to_be_its_own(store, owner):
    if owner is not None:
        await source()
        await moved("source", user_id=owner)

    assert await copy(WordsFrom(task_id="source", unaltered=["words"]), done_when="Sent") == [OLD, "new"]


async def test_another_persons_words_are_not_compared(store):
    await source()
    await moved("source", user_id="somebody-else")

    assert await copy(WordsFrom(task_id="source")) == ["new", None]


@pytest.mark.parametrize("owner", [ANN, "somebody-else", None], ids=["one's own", "another person's", "gone"])
async def test_words_proposed_in_a_conversation_are_as_old_as_it_where_left_as_they_were(store, owner):
    if owner is not None:
        await made(store, "chat", user_id=owner)
        async with get_session_factory()() as session, session.begin():
            await session.execute(update(ThreadMetaRow).where(ThreadMetaRow.thread_id == "chat").values(began_at=LONG_AGO))

    found = await copy(WordsFrom(thread_id="chat", unaltered=["words"]), done_when="Sent")

    assert found == [LONG_AGO if owner == ANN else OLD, "new"]


@pytest.mark.parametrize("given", [{}, {"task_id": "a", "work_id": "b"}, {"task_id": "a", "thread_id": "c"}, {"thread_id": "c", "suggestion": True}, {"task_id": "a", "suggestion": True}, {"task_id": "a", "began_at": "2001-01-01"}])
async def test_a_request_names_one_source_and_no_age(given):
    with pytest.raises(ValidationError):
        WordsFrom(**given)


async def test_the_page_says_where_its_words_were_copied_from(page):
    first = await make(page)
    async with page.stores.sf() as session, session.begin():
        (await session.get(ScheduledTaskRow, first["id"])).prompt_changed_at = LONG_AGO

    second = await make(page, words_from={"task_id": first["id"]})

    async with page.stores.sf() as session:
        assert at((await session.get(ScheduledTaskRow, second["id"])).prompt_changed_at) == LONG_AGO


# ── A synth's assignments and tasks ───────────────────────────────────────


async def began(company_or_sf, work_id):
    async with company_or_sf() as session:
        return at((await session.get(AgentWorkRow, work_id)).began_at)


async def test_a_copied_assignment_begins_with_the_one_it_copies(execution):
    service, admitted, row, sf = execution
    await move(sf, AgentWorkRow, AgentWorkRow.id == row["id"], created_at=LONG_AGO)
    given = {"operation_id": operation(), "objective": row["objective"], "success_criteria": row["success_criteria"], "words_from": {"work_id": row["id"]}}

    copied = await service.work.delegate(actor=ALICE, instance_id=admitted.instance.id, request=DelegateWork(**given))
    reworded = await service.work.delegate(actor=ALICE, instance_id=admitted.instance.id, request=DelegateWork(**{**given, "operation_id": operation(), "objective": "Anew", "success_criteria": "Anew"}))

    assert await began(sf, copied["id"]) == LONG_AGO
    assert await began(sf, reworded["id"]) is None


async def test_a_suggestion_taken_as_it_stands_is_as_old_as_the_conversation_it_came_from(execution):
    service, admitted, row, sf = execution
    scope = await service.reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
    admitted = replace(admitted, work=scope)
    await scope.bind(admitted, run_record(admitted, scope), admitted.thread_incarnation)
    current = await service.work.get(actor=ALICE, instance_id=admitted.instance.id, work_id=row["id"])
    await scope.report(admitted, ReportWork(operation_id=operation(), expected_revision=current["revision"], action="suggest", statement="Check the links"))
    await move(sf, ThreadMetaRow, ThreadMetaRow.thread_id == admitted.thread_id, began_at=LONG_AGO)
    words = {"work_id": row["id"], "suggestion": True, "unaltered": ["words"]}

    async def given(objective, **source):
        made_one = await service.work.delegate(actor=ALICE, instance_id=admitted.instance.id, request=DelegateWork(operation_id=operation(), objective=objective, success_criteria="", words_from={**words, **source}))
        return await began(sf, made_one["id"])

    assert await given("Check the links") == LONG_AGO
    assert await given("Check the pictures", unaltered=[]) is None
    assert await given("Check the links", work_id="0" * 32) == OLD


@pytest.mark.usefixtures("open_tasks")
async def test_a_copy_of_a_synths_task_keeps_its_age(company, ask):
    body = {"instance_id": company.instance.id, "objective": "Write the report", "schedule_type": "cron", "schedule_spec": {"cron": "0 9 * * 1"}, "timezone": "UTC"}
    first = await ask("POST", TASKS, operation_id=operation(), success_criteria="Sent", **body)
    assert first.status_code == 201, first.text
    await move(company.sf, ScheduledTaskRow, ScheduledTaskRow.id == first.json()["id"], prompt_changed_at=LONG_AGO)

    second = await ask("POST", TASKS, operation_id=operation(), success_criteria="Sent and filed", words_from={"task_id": first.json()["id"]}, **body)

    assert second.status_code == 201, second.text
    found = await company.task(second.json()["id"])
    assert at(found.prompt_changed_at) == LONG_AGO
    assert at(found.done_when_changed_at) > LONG_AGO


async def test_an_assignment_proposed_in_a_synths_conversation_is_as_old_as_it(execution):
    service, admitted, _row, sf = execution
    await move(sf, ThreadMetaRow, ThreadMetaRow.thread_id == admitted.thread_id, began_at=LONG_AGO)

    async def given(actor, thread_id):
        request = DelegateWork(operation_id=operation(), objective="Check the links", success_criteria="", words_from={"thread_id": thread_id, "unaltered": ["words"]})
        return await began(sf, (await service.work.delegate(actor=actor, instance_id=admitted.instance.id, request=request))["id"])

    assert await given(ALICE, admitted.thread_id) == LONG_AGO
    assert await given(ALICE, "gone") == OLD
    # One that a person may not read says nothing, though its row names them.
    await move(sf, ThreadMetaRow, ThreadMetaRow.thread_id == admitted.thread_id, user_id="carol")
    async with sf() as session:
        told = await words_from.words_since(session, WordsFrom(thread_id=admitted.thread_id, unaltered=["words"]), "carol", "Check the links", None)
    assert told == (OLD, None)


async def test_the_chats_files_tell_its_age_and_it_is_not_asked_twice(execution, monkeypatch):
    service, admitted, _row, sf = execution
    await move(sf, ThreadMetaRow, ThreadMetaRow.thread_id == admitted.thread_id, began_at=LONG_AGO)
    monkeypatch.setattr(work_files, "copy_conversation_files", AsyncMock(return_value=[]))
    asked = AsyncMock(return_value=(None, None))
    monkeypatch.setattr(words_from, "words_since", asked)
    request = DelegateWork(
        operation_id=operation(), objective="Check the links", success_criteria="", conversation_files={"thread_id": admitted.thread_id, "paths": ["uploads/a.csv"]}, words_from={"thread_id": admitted.thread_id, "unaltered": ["words"]}
    )

    made_one = await service.work.delegate(actor=ALICE, instance_id=admitted.instance.id, request=request)

    assert await began(sf, made_one["id"]) == LONG_AGO
    asked.assert_not_awaited()
