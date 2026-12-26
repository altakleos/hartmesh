"""The start after somebody else's answer happens once, whatever is cut off, sent again or changed around it."""

from datetime import UTC, datetime, timedelta

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_answer_starts import room as room
from test_answer_starts import told
from test_synth_worker import company as company
from test_task_in_hand import CASEY, turn_off
from test_task_in_hand import opened as opened
from test_task_in_hand import task as task
from test_task_switch import given as given
from test_task_switch import turn as turn
from test_timed_task_acts import ask as ask
from test_work_execution import execution as execution

from app.gateway import answer_starts
from app.telegram_bots.authority import AccessOff
from deerflow.agent_instances import task_access, timed_tasks
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, ExecutionUnavailable
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.spaces.runtime_owner import StorageRuntimeUnavailable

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


async def test_a_start_lost_before_its_run_is_made_again_a_few_times(room, monkeypatch):
    from app.gateway import work_execution

    await room.task.asks()
    same = operation()

    async def lost(request, service, execution, work_id, body, *, admission=None):
        scope = await service.reserve(execution=execution, work_id=work_id, request=body)
        ended = {"status": "failed", "contained_reason": "run-never-started", "settled_at": datetime.now(UTC)}
        await room.company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.id == scope.attempt_id, **ended)
        raise RuntimeError("the process ended")

    monkeypatch.setattr(work_execution, "activate_work_run", lost)
    for starts in (1, 2, 3, 3):
        await room.answer(CASEY, operation_id=same)
        assert await room.began() == ["bob"] * starts
    assert room.launched == []


async def after_a_restart(room, monkeypatch):
    """The next start of the Gateway, without its waiting."""
    monkeypatch.setattr(answer_starts, "PATIENCE_AT_START", ())
    await answer_starts.go_on_after_a_restart(room.company.app)


async def test_the_next_process_starts_what_an_answer_was_saved_for_once(room, monkeypatch):
    await room.task.asks()
    await room.task.answer(CASEY)
    for _ in range(2):
        await after_a_restart(room, monkeypatch)
        assert await room.began() == ["bob"]


@pytest.mark.parametrize("why", ["too old", "the giver answered", "the giver edited", "still closed"])
async def test_the_next_process_leaves_the_others(room, monkeypatch, why):
    await room.task.asks()
    await room.task.answer(BOB if why == "the giver answered" else CASEY)
    if why == "too old":
        await room.company.write(AgentWorkEventRow, created_at=datetime.now(UTC) - timedelta(minutes=61))
    elif why == "the giver edited":
        await room.task.command(BOB, "edit", objective="Compare three")
    elif why == "still closed":
        monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    await after_a_restart(room, monkeypatch)
    assert await room.began() == []


@pytest.fixture
def asked_to_start(monkeypatch):
    asked, whole = [], answer_starts.activate_work

    async def activate(*args, **kwargs):
        asked.append(kwargs["body"])
        return await whole(*args, **kwargs)

    monkeypatch.setattr(answer_starts, "activate_work", activate)
    return asked


@pytest.mark.parametrize("who", [BOB, CASEY], ids=["the giver", "a colleague"])
async def test_an_answer_lets_nothing_start_for_who_has_the_task_only_since(room, monkeypatch, asked_to_start, who):
    await room.task.asks()
    await room.task.answer(who)
    await turn_off(room.company, "bob")
    async with room.company.sf() as session:
        assert (await task_access.standing(session, room.task.id)).holder_id == "alice"
    await after_a_restart(room, monkeypatch)
    assert asked_to_start == [] and await room.began() == []


async def test_a_handover_after_the_answer_starts_nothing_for_the_new_owner(room, monkeypatch, asked_to_start):
    await turn_off(room.company, "bob")
    await room.task.asks(by=ALICE)
    await room.task.answer(CASEY)
    (kept,) = await room.company.rows(AgentWorkEventRow, AgentWorkEventRow.action == "human_response")
    assert kept.result["held_by"] == "alice"
    await room.company.write(AgentInstanceRow, AgentInstanceRow.id == room.company.instance.id, owner_id="erin")
    async with room.company.sf() as session:
        assert (await task_access.standing(session, room.task.id)).holder_id == "erin"
    await after_a_restart(room, monkeypatch)
    assert asked_to_start == [] and await room.began() == []


@pytest.mark.parametrize("when", ["while it waits", "right after the look"])
@pytest.mark.parametrize("reserved", [True, False], ids=["a reserved start", "a new start"])
async def test_a_handover_while_the_next_process_waits_starts_nothing(room, monkeypatch, reserved, when):
    from app.gateway import work_execution

    async def cut(request, service, execution, work_id, body, *, admission=None):
        await service.reserve(execution=execution, work_id=work_id, request=body)
        raise RuntimeError("the process ended")

    async def hand_over():
        # The two change places. Whoever had the task still uses the synth, so nothing else is in the way of the start.
        await room.company.write(AgentInstanceGrantRow, AgentInstanceGrantRow.user_id == "casey", user_id="alice")
        await room.company.write(AgentInstanceRow, AgentInstanceRow.id == room.company.instance.id, owner_id="casey")

    asked, whole, asks = [], answer_starts.activate_work, 1 if when == "while it waits" else 2

    async def activate(*args, **kwargs):
        asked.append(kwargs["body"])
        if len(asked) == 1:
            raise ExecutionUnavailable("agents-starting")
        await hand_over()
        return await whole(*args, **kwargs)

    async def waits(_seconds):
        if when == "while it waits":
            await hand_over()

    await turn_off(room.company, "bob")
    await room.task.asks(by=ALICE)
    if reserved:
        with monkeypatch.context() as ending:
            ending.setattr(work_execution, "activate_work_run", cut)
            await room.answer(CASEY)
    else:
        await room.task.answer(CASEY)
    monkeypatch.setattr(answer_starts, "activate_work", activate)
    monkeypatch.setattr(answer_starts, "pause", waits)
    await answer_starts.go_on_after_a_restart(room.company.app)
    async with room.company.sf() as session:
        assert (await task_access.standing(session, room.task.id)).holder_id == "casey"
    assert (room.launched, len(asked)) == ([], asks)
    assert [attempt.run_id for attempt in await room.company.rows(AgentWorkAttemptRow)] == ([None] if reserved else [])


async def test_an_answer_from_before_the_tasks_were_opened_starts_nothing(room, monkeypatch, asked_to_start):
    await room.task.asks()
    with monkeypatch.context() as closed:
        closed.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
        await room.task.answer(ALICE)
    await after_a_restart(room, monkeypatch)
    assert asked_to_start == [] and await room.began() == []


@pytest.mark.parametrize("did", ["request_input", "revise_input", "assess_input"])
async def test_an_answer_the_synth_took_in_or_asked_beyond_starts_nothing(room, monkeypatch, asked_to_start, did):
    await room.task.asks()
    await room.task.answer(CASEY)
    row = await room.task.row()
    async with room.company.sf() as session, session.begin():
        said = {"actor_id": "synth", "actor_kind": "nonhuman", "action": did, "revision": row.revision + 1, "assignment_revision": row.assignment_revision, "request": {}, "result": {}}
        session.add(AgentWorkEventRow(id=operation(), instance_id=row.instance_id, work_id=row.id, operation_id=operation(), **said))
    await after_a_restart(room, monkeypatch)
    assert asked_to_start == [] and await room.began() == []


async def test_a_start_that_was_stopped_before_its_run_is_not_asked_for_again(room, monkeypatch, asked_to_start):
    from app.gateway import work_execution

    await room.task.asks()
    whole = work_execution.activate_work_run

    async def cut(request, service, execution, work_id, body, *, admission=None):
        await service.reserve(execution=execution, work_id=work_id, request=body)
        raise RuntimeError("the process ended")

    monkeypatch.setattr(work_execution, "activate_work_run", cut)
    await room.answer(CASEY)
    monkeypatch.setattr(work_execution, "activate_work_run", whole)
    (attempt,) = await room.company.rows(AgentWorkAttemptRow)
    await room.task.command(BOB, "stop", attempt_id=attempt.id)
    assert len(asked_to_start) == 1
    await after_a_restart(room, monkeypatch)
    assert len(asked_to_start) == 1 and room.launched == []


async def test_nobody_is_told_in_whose_hands_the_task_was(room):
    await room.task.asks()
    same = operation()
    told_twice = [await room.answer(CASEY, operation_id=same) for _ in range(2)]
    row = await room.task.row()
    history = await room.task.work.history(actor=CASEY, instance_id=row.instance_id, work_id=row.id, limit=50, offset=0)
    assert "human_response" in {event["action"] for event in history}
    assert "held_by" not in str([told_twice, history])


async def test_the_next_process_waits_until_the_synth_can_work(room, monkeypatch):
    whole, refusals = answer_starts.activate_work, [ExecutionUnavailable("agents-starting"), StorageRuntimeUnavailable("starting"), AgentConflict("It ends", reason="attempt-unsettled")]

    async def not_yet(*args, **kwargs):
        if refusals:
            raise refusals.pop()
        return await whole(*args, **kwargs)

    async def at_once(_seconds):
        pass

    await room.task.asks()
    await room.task.answer(CASEY)
    monkeypatch.setattr(answer_starts, "activate_work", not_yet)
    monkeypatch.setattr(answer_starts, "pause", at_once)
    await answer_starts.go_on_after_a_restart(room.company.app)
    assert refusals == [] and await room.began() == ["bob"]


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


@pytest.mark.parametrize(
    ("ended_by", "level"),
    [
        (RuntimeError("broken"), "ERROR"),
        (HTTPException(500, "broken"), "ERROR"),
        (AgentConflict("Reopen it", reason="work-closed"), "INFO"),
        (AgentDenied("Unavailable"), "INFO"),
        (AccessOff(), "INFO"),
        (HTTPException(409, "No"), "INFO"),
    ],
    ids=lambda value: f"{type(value).__name__}-{getattr(value, 'status_code', '')}" if isinstance(value, Exception) else value,
)
async def test_a_fault_is_logged_as_one_and_a_refusal_is_not(room, monkeypatch, caplog, ended_by, level):
    async def ends(*args, **kwargs):
        raise ended_by

    monkeypatch.setattr(answer_starts, "activate_work", ends)
    await room.task.asks()
    with caplog.at_level("INFO", logger=answer_starts.__name__):
        assert told(await room.answer(CASEY)) == {"started": False, "waits_for": "bob"}
    (line,) = [record for record in caplog.records if record.name == answer_starts.__name__]
    assert (line.levelname, line.exc_info and line.exc_info[1]) == (level, ended_by if level == "ERROR" else None)
    assert room.task.id in line.getMessage()
    assert not [private for private in ("The second", "bob", "casey") if private in line.getMessage()]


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
