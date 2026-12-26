"""The start after somebody else's answer happens once, whatever is cut off, sent again or changed around it."""

from datetime import UTC, datetime

import pytest
from _storage_spaces_test_support import BOB, operation
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_answer_starts import room as room
from test_answer_starts import told
from test_synth_worker import company as company
from test_task_in_hand import CASEY
from test_task_in_hand import opened as opened
from test_task_in_hand import task as task
from test_task_switch import given as given
from test_task_switch import turn as turn
from test_timed_task_acts import ask as ask
from test_work_execution import execution as execution

from app.gateway import answer_starts
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow

pytestmark = pytest.mark.asyncio


async def test_the_same_answer_again_starts_nothing_more(room):
    await room.task.asks()
    same = operation()
    first, second = await room.answer(CASEY, operation_id=same), await room.answer(CASEY, operation_id=same)
    assert (first["receipt"], told(second)) == (second["receipt"], {"started": True})
    assert await room.began() == ["bob"]


async def test_an_answer_whose_start_was_cut_off_is_started_when_it_comes_again(room):
    await room.task.asks()
    same = operation()
    await room.task.answer(CASEY, operation_id=same)
    assert await room.began() == []
    assert told(await room.answer(CASEY, operation_id=same)) == {"started": True}
    assert await room.began() == ["bob"]


async def test_a_start_that_was_cut_off_before_its_run_gets_it_when_the_answer_comes_again(room, monkeypatch):
    from app.gateway import work_execution

    await room.task.asks()
    same, whole = operation(), work_execution.activate_work_run

    async def cut(request, service, execution, work_id, body, *, admission=None):
        await service.reserve(execution=execution, work_id=work_id, request=body)
        raise RuntimeError("the process ended")

    monkeypatch.setattr(work_execution, "activate_work_run", cut)
    await room.answer(CASEY, operation_id=same)
    assert room.launched == []
    monkeypatch.setattr(work_execution, "activate_work_run", whole)
    assert told(await room.answer(CASEY, operation_id=same)) == {"started": True}
    assert await room.began() == ["bob"]


async def test_it_waits_a_moment_for_the_work_that_asked_to_end(room, monkeypatch):
    await room.task.asks()
    row = await room.task.row()
    async with room.company.sf() as session, session.begin():
        stands = {"assignment_revision": row.assignment_revision, "definition_revision": row.definition_revision}
        session.add(AgentWorkAttemptRow(id=operation(), work_id=row.id, activation_id=operation(), requester_id="bob", instance_generation=1, status="running", request={}, **stands))

    async def ends(_seconds):
        async with room.company.sf() as session, session.begin():
            # Its end is written down as a change of the task, too.
            await session.execute(update(AgentWorkAttemptRow).where(AgentWorkAttemptRow.run_id.is_(None)).values(status="succeeded", settled_at=datetime.now(UTC)))
            await session.execute(update(AgentWorkRow).where(AgentWorkRow.id == row.id).values(revision=AgentWorkRow.revision + 1))

    monkeypatch.setattr(answer_starts, "PATIENCE", (1,))
    monkeypatch.setattr(answer_starts, "pause", ends)
    assert told(await room.answer(CASEY)) == {"started": True}
    assert len(room.launched) == 1


@pytest.mark.parametrize("person_too", [False, True], ids=["the work ended", "and the giver edited"])
async def test_the_work_that_asked_ends_between_the_look_and_the_start(room, monkeypatch, person_too):
    await room.task.asks()
    row, whole, settled = await room.task.row(), answer_starts.activate_work, []
    async with room.company.sf() as session, session.begin():
        stands = {"assignment_revision": row.assignment_revision, "definition_revision": row.definition_revision}
        session.add(AgentWorkAttemptRow(id=operation(), work_id=row.id, activation_id=operation(), requester_id="bob", instance_generation=1, status="running", request={}, **stands))

    async def ending(*args, **kwargs):
        if not settled:
            settled.append(True)
            async with room.company.sf() as session, session.begin():
                await session.execute(update(AgentWorkAttemptRow).where(AgentWorkAttemptRow.run_id.is_(None)).values(status="succeeded", settled_at=datetime.now(UTC)))
                await session.execute(update(AgentWorkRow).where(AgentWorkRow.id == row.id).values(revision=AgentWorkRow.revision + 1))
            if person_too:
                await room.task.command(BOB, "edit", objective="Compare three")
        return await whole(*args, **kwargs)

    async def at_once(_seconds):
        pass

    monkeypatch.setattr(answer_starts, "activate_work", ending)
    monkeypatch.setattr(answer_starts, "PATIENCE", (1,))
    monkeypatch.setattr(answer_starts, "pause", at_once)
    assert told(await room.answer(CASEY)) == ({"started": False, "waits_for": "bob"} if person_too else {"started": True})
    assert settled and len(room.launched) == (0 if person_too else 1)


async def test_what_was_changed_since_is_not_started_by_the_answer_coming_again(room):
    await room.task.asks()
    same = operation()
    await room.task.answer(CASEY, operation_id=same)
    await room.task.command(BOB, "edit", objective="Compare three")
    assert told(await room.answer(CASEY, operation_id=same)) == {"started": False, "waits_for": "bob"}
    assert await room.began() == []


async def test_a_change_while_the_start_is_being_prepared_is_not_started_either(room, monkeypatch):
    whole, changed = AsyncSession.get, []

    async def get(self, model, *args, **kwargs):
        if model is AgentWorkRow and not changed:
            changed.append(True)
            await room.task.command(BOB, "edit", objective="Compare three")
        return await whole(self, model, *args, **kwargs)

    await room.task.asks()
    same = operation()
    await room.task.answer(CASEY, operation_id=same)
    async with room.company.sf() as session:
        given = await session.scalar(select(AgentWorkEventRow).where(AgentWorkEventRow.operation_id == same))
    monkeypatch.setattr(AsyncSession, "get", get)
    assert await answer_starts._next(room.task.work, given) is None
    assert changed


async def test_it_goes_on_although_the_task_closes_right_after_the_answer(room, monkeypatch):
    whole = answer_starts.activate_work

    async def closing(*args, **kwargs):
        await room.company.write(AgentWorkRow, AgentWorkRow.id == room.task.id, open_to_everyone=False)
        return await whole(*args, **kwargs)

    monkeypatch.setattr(answer_starts, "activate_work", closing)
    await room.task.asks()
    assert told(await room.answer(CASEY)) == {"started": True}
    assert await room.began() == ["bob"]
