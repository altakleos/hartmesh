"""Where a synth's conversations begin: a branch with its source, an assignment with its words."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import CAROL
from sqlalchemy import delete, update
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_synth_assignments import folder as folder
from test_synth_assignments import giving
from test_synth_assignments import synth as synth
from test_synth_branch import branch, checkpoint
from test_synth_branch import surface as surface
from test_synth_worker import company as company
from test_synth_worker import open_tasks as open_tasks
from test_timed_task_acts import TASKS
from test_timed_task_acts import ask as ask
from test_work_execution import activation, run_record
from test_work_execution import execution as execution

from deerflow.agent_instances.contract import DefinitionSnapshot
from deerflow.agent_instances.work_execution_contract import ReportWork
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentDefinitionRevisionRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow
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


@pytest.mark.asyncio
async def test_a_timed_assignment_is_as_old_as_what_its_task_says_of_when_it_is_done(company):
    await company.give()
    await company.tasks.update("weekly", user_id="alice", updates={"prompt": "Write another report"}, kinds={"agent_work"})
    async with company.sf() as session, session.begin():
        (await session.get(ScheduledTaskDetailsRow, "weekly")).done_when = "The report is sent"
    await move(company.sf, ScheduledTaskRow, ScheduledTaskRow.id == "weekly", done_when_changed_at=LONG_AGO)
    await company.poll()
    ((_time, piece),) = await company.history()
    assert await thread(company.sf, await assignment_thread(company, piece.work_id)) == (LONG_AGO, "launch")


@pytest.mark.asyncio
@pytest.mark.usefixtures("open_tasks")
async def test_the_owners_change_says_when_a_synths_task_got_its_finish_line(company, ask):
    body = {"instance_id": company.instance.id, "operation_id": operation(), "objective": "Write the report", "schedule_type": "cron", "schedule_spec": {"cron": "0 9 * * 1"}, "timezone": "UTC"}
    made = await ask("POST", TASKS, **body)
    assert made.status_code == 201, made.text
    task_id, revision = made.json()["id"], made.json()["revision"]
    assert (await company.task(task_id)).done_when_changed_at is None

    async def changed_to(words):
        nonlocal revision
        answer = await ask("PATCH", f"{TASKS}/{task_id}", operation_id=operation(), revision=revision, success_criteria=words)
        assert answer.status_code == 200, answer.text
        revision = answer.json()["revision"]
        return at((await company.task(task_id)).done_when_changed_at)

    assert await changed_to("Sent") > LONG_AGO
    await move(company.sf, ScheduledTaskRow, ScheduledTaskRow.id == task_id, done_when_changed_at=LONG_AGO)
    assert await changed_to("Sent") == LONG_AGO
    assert await changed_to("Sent and filed") > LONG_AGO


async def derived_from(execution, work_id, chat, *, statement="Check links"):
    """The synth works on the assignment in its conversation and hands on a follow-up; returns that one."""
    service, admitted, _row, sf = execution
    admitted = await admitted.authority.execution(actor=ALICE, thread_id=chat)
    current = await service.work.get(actor=ALICE, instance_id=admitted.instance.id, work_id=work_id)
    scope = await service.reserve(execution=admitted, work_id=work_id, request=activation(admitted, current))
    admitted = replace(admitted, work=scope)
    run = run_record(admitted, scope)
    await scope.bind(admitted, run, admitted.thread_incarnation)
    current = (await scope.context(admitted))["work"]
    told = await scope.report(admitted, ReportWork(operation_id=operation(), expected_revision=current["revision"], action="derive", statement=statement, success_criteria="List broken links"))
    assert "began_at" not in told
    run.status = "error"
    await scope.finish(admitted, run, settled=True)
    return told["next_action"].rsplit(" ", 1)[1]


async def may_hand_on(execution):
    service, admitted, row, sf = execution
    config = {"name": "analyst", "work_policy": {"enabled": True, "allow_derived": True, "max_derived_per_activation": 1}}
    definition = DefinitionSnapshot.capture(owner_id="alice", config=config, soul="Maintain useful technical documentation.")
    async with sf() as session, session.begin():
        session.add(AgentDefinitionRevisionRow(revision=definition.revision, owner_id=definition.owner_id, config=definition.config, soul=definition.soul))
        await session.flush()
        (await session.get(AgentInstanceRow, admitted.instance.id)).definition_revision = definition.revision
        (await session.get(AgentWorkRow, row["id"])).definition_revision = definition.revision


@pytest.mark.asyncio
async def test_a_handed_on_assignment_begins_with_the_conversation_it_came_from(execution):
    service, admitted, row, sf = execution
    await may_hand_on(execution)
    await move(sf, ThreadMetaRow, ThreadMetaRow.thread_id == admitted.thread_id, began_at=LONG_AGO)

    child = await derived_from(execution, row["id"], admitted.thread_id)
    # Taken when it was handed on: what becomes of the source afterwards changes nothing.
    async with sf() as session, session.begin():
        await session.execute(delete(ThreadMetaRow).where(ThreadMetaRow.thread_id == admitted.thread_id))
    second = (await admitted.authority.assignment(actor=ALICE, instance_id=admitted.instance.id, work_id=child))["thread_id"]
    assert await thread(sf, second) == (LONG_AGO, "branch")

    grandchild = await derived_from(execution, child, second, statement="Check the images")
    third = (await admitted.authority.assignment(actor=ALICE, instance_id=admitted.instance.id, work_id=grandchild))["thread_id"]
    assert await thread(sf, third) == (LONG_AGO, "branch")


@pytest.mark.asyncio
async def test_an_assignment_given_with_files_of_a_conversation_begins_with_that_conversation(folder):
    await move(folder.sf, ThreadMetaRow, ThreadMetaRow.thread_id == folder.thread_id, began_at=LONG_AGO)

    record = await folder.work.delegate(actor=ALICE, instance_id=folder.instance.id, request=giving(folder, "outputs/report.md"))

    made = await folder.authority.assignment(actor=ALICE, instance_id=folder.instance.id, work_id=record["id"])
    assert await thread(folder.sf, made["thread_id"]) == (LONG_AGO, "branch")
