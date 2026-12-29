"""Where a synth's conversations begin: a branch with its source, an assignment with its words."""

from datetime import UTC, datetime, timedelta

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import CAROL
from sqlalchemy import delete, update
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_synth_branch import branch, checkpoint
from test_synth_branch import surface as surface
from test_synth_worker import company as company
from test_synth_worker import open_tasks as open_tasks
from test_timed_task_acts import TASKS
from test_timed_task_acts import ask as ask
from test_work_execution import execution as execution

from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.thread_meta import ThreadMetaRepository
from deerflow.persistence.thread_meta.beginning import OLD, Beginning
from deerflow.persistence.thread_meta.model import ThreadMetaRow

LONG_AGO = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
CLAIM = {"began_at": "2001-01-01T00:00:00+00:00", "began_as": "launch", "prompt_changed_at": "2001-01-01T00:00:00+00:00"}


def at(value):
    return value if value is None or value.tzinfo else value.replace(tzinfo=UTC)


async def thread(sf, thread_id):
    async with sf() as session:
        found = await session.get(ThreadMetaRow, thread_id)
        return at(found.began_at), found.began_as


async def move(sf, table, *where, **values):
    async with sf() as session, session.begin():
        await session.execute(update(table).where(*where).values(**values))


async def assignment_thread(company, work_id):
    (binding,) = await company.rows(AgentConversationRow, AgentConversationRow.work_id == work_id)
    return binding.thread_id


@pytest.mark.asyncio
async def test_a_branch_of_a_synths_conversation_begins_with_its_source(surface):
    made = await surface.post(BOB, "/conversations", creation_id=operation(), metadata=CLAIM, **CLAIM)
    assert made.status_code in {201, 422}, made.text
    if made.status_code == 422:
        made = await surface.post(BOB, "/conversations", creation_id=operation())
    chat = made.json()["thread_id"]
    assert await thread(surface.sf, chat) == (None, None)
    first = await checkpoint(surface, chat, {"messages": [{"type": "human", "id": "human", "content": "hi"}]}, step=1)
    await checkpoint(surface, chat, {"messages": [{"type": "human", "id": "human", "content": "hi"}, {"type": "ai", "id": "answer", "content": "hello"}]}, step=2, parent=first)
    await move(surface.sf, ThreadMetaRow, ThreadMetaRow.thread_id == chat, began_at=LONG_AGO)
    answer = await branch(surface, BOB, chat)
    assert answer.status_code == 200, answer.text
    assert await thread(surface.sf, answer.json()["thread_id"]) == (LONG_AGO, "branch")


@pytest.mark.asyncio
async def test_an_assignments_conversation_begins_when_the_assignment_was_made(surface):
    work_id = await surface.assignment()
    await move(surface.sf, AgentWorkRow, AgentWorkRow.id == work_id, created_at=LONG_AGO)
    made = await surface.authority.assignment(actor=ALICE, instance_id=surface.agent.id, work_id=work_id)
    assert await thread(surface.sf, made["thread_id"]) == (LONG_AGO, None)


@pytest.mark.asyncio
async def test_a_timed_assignment_is_a_launch_with_the_words_of_its_task(company):
    await company.give()
    await move(company.sf, ScheduledTaskRow, ScheduledTaskRow.id == "weekly", prompt_changed_at=LONG_AGO)
    await company.poll()
    ((_time, piece),) = await company.history()
    assert await thread(company.sf, await assignment_thread(company, piece.work_id)) == (LONG_AGO, "launch")


@pytest.mark.asyncio
async def test_words_changed_before_the_first_start_do_not_make_the_conversation_newer(company, monkeypatch):
    """The assignment keeps the words it was made with, so the task's later change says nothing about them."""
    from test_synth_worker import CUTS, Killed

    await company.give()
    await move(company.sf, ScheduledTaskRow, ScheduledTaskRow.id == "weekly", created_at=LONG_AGO, prompt_changed_at=LONG_AGO)
    with monkeypatch.context() as patched:
        CUTS["the assignment is made"](patched)
        with pytest.raises(Killed):
            await company.poll()
    await company.tasks.update("weekly", user_id="alice", updates={"prompt": "Write another report"}, kinds={"agent_work"})
    await company.start_again_after_the_end()
    await company.poll(3)
    ((_time, piece),) = await company.history()
    assert await thread(company.sf, await assignment_thread(company, piece.work_id)) == (LONG_AGO, "launch")


@pytest.mark.asyncio
@pytest.mark.usefixtures("open_tasks")
async def test_the_owners_change_of_a_synths_task_says_when_its_words_changed_and_takes_no_moment(company, ask):
    body = {"instance_id": company.instance.id, "operation_id": operation(), "objective": "Write the report", "schedule_type": "cron", "schedule_spec": {"cron": "0 9 * * 1"}, "timezone": "UTC"}
    refused = await ask("POST", TASKS, **body, **CLAIM)
    made = refused if refused.status_code == 201 else await ask("POST", TASKS, **body)
    assert made.status_code == 201, made.text
    task_id = made.json()["id"]
    await move(company.sf, ScheduledTaskRow, ScheduledTaskRow.id == task_id, prompt_changed_at=LONG_AGO)

    async def changed_at():
        return at((await company.task(task_id)).prompt_changed_at)

    revision = made.json()["revision"]
    for change in ({"name": "Monday"}, {"success_criteria": "Sent"}, {"objective": "Write the report"}, dict(CLAIM)):
        answer = await ask("PATCH", f"{TASKS}/{task_id}", operation_id=operation(), revision=revision, **change)
        if answer.status_code == 200:
            revision = answer.json()["revision"]
        assert await changed_at() == LONG_AGO, change
    answer = await ask("PATCH", f"{TASKS}/{task_id}", operation_id=operation(), revision=revision, objective="Write another report")
    assert answer.status_code == 200, answer.text
    assert await changed_at() > LONG_AGO


@pytest.mark.asyncio
async def test_a_side_chat_of_a_synths_conversation_begins_with_it_only_for_somebody_in_it(surface):
    chat = await surface.chat(BOB)
    await move(surface.sf, ThreadMetaRow, ThreadMetaRow.thread_id == chat, began_at=LONG_AGO)
    store = ThreadMetaRepository(surface.sf, instance_authority=surface.authority)
    for person, began in ((BOB, LONG_AGO), (CAROL, OLD)):
        thread_id = operation()
        await store.create(thread_id, user_id=person.subject_id, beginning=Beginning("side_chat", source=chat))
        assert await thread(surface.sf, thread_id) == (began, "side_chat"), person


@pytest.mark.asyncio
async def test_a_side_chat_of_a_synths_conversation_is_old_for_who_began_it_and_was_removed_from_it(surface):
    chat = await surface.chat(BOB)
    await move(surface.sf, ThreadMetaRow, ThreadMetaRow.thread_id == chat, began_at=LONG_AGO + timedelta(days=30))
    async with surface.sf() as session, session.begin():
        await session.execute(delete(AgentConversationParticipantRow).where(AgentConversationParticipantRow.thread_id == chat, AgentConversationParticipantRow.user_id == BOB.subject_id))
        assert (await session.get(ThreadMetaRow, chat)).user_id == BOB.subject_id
    thread_id = operation()

    await ThreadMetaRepository(surface.sf, instance_authority=surface.authority).create(thread_id, user_id=BOB.subject_id, beginning=Beginning("side_chat", source=chat))

    assert await thread(surface.sf, thread_id) == (OLD, "side_chat")
