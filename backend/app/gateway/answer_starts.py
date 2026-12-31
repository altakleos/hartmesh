"""Lets a task of a synth go on with the answer of somebody who does not have it in hand.

Whoever has it in hand answers and then starts the work themselves. Of anybody
else the answer is all they give, so the host starts it: as the work of
whoever has it in hand, by their rights and limits. The start has its id from
the answer. So the same answer sent again, or a process that ended in between,
starts the work once.

The work inherits nothing of the request or the chat the answer came from:
everything bound there is about the person who answered.

What cannot start keeps the answer, and waits for "Resume" from that person.

A process can end between the answer and its start. The next one looks for such
answers of the last hour when it starts, also where a start was refused.
"""

import asyncio
import logging
from contextvars import Context
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import and_, or_, select

from app.gateway.work_execution import activate_work
from app.telegram_bots.authority import AccessOff, CeilingRefused, internal_request, require
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, NotGiver, Refusal
from deerflow.agent_instances.work import ANSWERS, HELD_BY, UNRESOLVED, AgentWork
from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.agent_instances.work_files import derived
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.runtime.user_context import bind_authenticated_user, set_current_user
from deerflow.spaces.contract import InvalidPrincipal, PrincipalRef, SpaceConflict, SpaceDenied
from deerflow.spaces.runtime_owner import StorageRuntimeUnavailable
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

RIGHTS = ("agents:read", "agents:write", "runs:create")
# The work that asked may still be ending when somebody is quick. In seconds.
PATIENCE = (0.5, 1, 2, 3)
# Its end is a change of the task as well. After one a person made, ``_next`` starts nothing.
_ENDING = frozenset({"attempt-running", "attempt-unsettled", "work-changed"})
# At a start of the Gateway the work of the one before is still being ended, and the synths' rooms are not ready yet.
PATIENCE_AT_START = (5,) * 120
_NOT_READY = frozenset({"restarting", "starting-elsewhere", "storage-busy", "execution-unavailable", "lifecycle-pending"})
# What says no to a start as it should. Anything else that ends one is a fault.
_REFUSALS = (Refusal, AgentDenied, AgentConflict, AccessOff, CeilingRefused, InvalidPrincipal, SpaceDenied, SpaceConflict, StorageRuntimeUnavailable)
MISSED_FOR = timedelta(hours=1)
# What the synth did since the answer that leaves nothing to start for it: it took the answer in, or asks something newer.
_TAKEN_UP = ("assess_input", "request_input", "revise_input")
# How often one answer starts the work anew when the process ended before there was a run.
MAX_STARTS = 3
pause = asyncio.sleep


async def answer(request, work, *, actor, instance_id, operation_id, save) -> dict:
    """What ``save`` answers, and for somebody without the task in hand whether the work goes on and, if not, for whom it waits."""

    async def perform():
        value = await save()
        return {**value, **await go_on(request.app, work, actor=actor, instance_id=instance_id or value["instance_id"], operation_id=operation_id)}

    # Whoever answered may be gone before the start: it is not left between the two.
    return await await_drained(perform())


async def go_on_after_a_restart(app) -> None:
    """Start what an answer was saved for shortly before the last process ended."""
    agents = getattr(app.state, "agent_instances", None)
    if agents is None or not timed_tasks.SYNTH_TASKS_READY:
        return
    work, event = AgentWork(agents), AgentWorkEventRow
    async with work._sf() as session:
        recent = event.actor_kind == "human", event.action.in_(ANSWERS), event.created_at > datetime.now(UTC) - MISSED_FOR
        answers = list(await session.scalars(select(event).where(*recent).order_by(event.created_at)))
    starts = (go_on(app, work, actor=PrincipalRef("human", given.actor_id), instance_id=given.instance_id, operation_id=given.operation_id, at_start=True) for given in answers)
    for failed in await asyncio.gather(*starts, return_exceptions=True):
        if isinstance(failed, Exception):
            logger.error("An answer from before the restart could not be looked at", exc_info=failed)


async def go_on(app, work, *, actor, instance_id, operation_id, at_start=False) -> dict:
    """After an answer or a decision was saved under this id. Says nothing to whoever has the task in hand."""
    if not timed_tasks.SYNTH_TASKS_READY:
        return {}
    event = AgentWorkEventRow
    async with work._sf() as session:
        given = await session.scalar(select(event).where(event.instance_id == instance_id, event.operation_id == operation_id))
        held = await task_access.standing(session, given.work_id)
    if held.holder_id == actor.subject_id:
        return {}
    patience, passes = (PATIENCE_AT_START, _ENDING | _NOT_READY) if at_start else (PATIENCE, _ENDING)
    for seconds in (*patience, None):
        start = await _next(work, given)
        if start is None:
            break
        try:
            await asyncio.create_task(_start_as(app, given, start), context=Context())
            break
        except Exception as exc:
            reason = "execution-unavailable" if isinstance(exc, StorageRuntimeUnavailable) else getattr(exc, "reason", None)
            if reason not in passes or seconds is None:
                if isinstance(exc, _REFUSALS) or (isinstance(exc, HTTPException) and exc.status_code < 500):
                    logger.info("Task %s does not go on with the answer it was given: %s", given.work_id, reason or type(exc).__name__)
                else:
                    logger.error("Task %s could not go on with the answer it was given", given.work_id, exc_info=exc)
                break
            await pause(seconds)
    if await _went_on(work, given):
        return {"started": True}
    async with work._sf() as session:
        return {"started": False, "waits_for": (await task_access.standing(session, given.work_id)).holder_id}


async def _still_theirs(session, given) -> bool:
    """Whether somebody else than who answered had the task then and has it now. Whoever has it only since never let it go on in their name."""
    holder_id = given.result.get(HELD_BY)
    return holder_id not in {None, given.actor_id} and holder_id == (await task_access.standing(session, given.work_id)).holder_id


async def _start_as(app, given, start) -> None:
    """In a context of its own. It is their work, but they are not here: nobody signed in for it."""
    holder_id = given.result[HELD_BY]

    async def admission(session):
        # The task can change hands after ``_next`` looked. A start asked for again is not checked for that otherwise.
        if not await _still_theirs(session, given):
            raise NotGiver

    set_current_user(SimpleNamespace(id=holder_id))
    with bind_authenticated_user(None):
        await require(holder_id, *RIGHTS)
        await activate_work(internal_request(app, holder_id), instance_id=given.instance_id, work_id=given.work_id, body=start, admission=admission)


def _start_ids(given) -> list[str]:
    return [derived("go-on-with-an-answer", given.id, *([str(number)] if number else [])) for number in range(MAX_STARTS)]


async def _next(work, given) -> ActivateWork | None:
    """The start to ask for, or None if there is one already, the task changed hands, or a person has done something with it since."""
    attempt, event = AgentWorkAttemptRow, AgentWorkEventRow
    async with work._sf() as session:
        if not await _still_theirs(session, given):
            return None
        ids = _start_ids(given)
        # The row first: what a person does after this read is refused as a change, what they did before it is found below.
        row = await session.get(AgentWorkRow, given.work_id)
        by_a_person = and_(event.actor_kind == "human", event.operation_id.not_in(ids))
        since = select(event.id).where(event.work_id == given.work_id, event.revision > given.revision, or_(by_a_person, event.action.in_(_TAKEN_UP)))
        if await session.scalar(since.limit(1)) is not None:
            return None
        begun = {row.activation_id: row for row in await session.scalars(select(attempt).where(attempt.work_id == given.work_id, attempt.activation_id.in_(ids)))}
        for last in begun.values():
            if last.run_id is None and last.status == "starting":
                # Cut off before its run: exactly the same start again finds it.
                return ActivateWork.model_validate(last.request)
            if last.run_id is not None or last.contained_reason != "run-never-started":
                return None
        if len(begun) == MAX_STARTS:
            return None
        return ActivateWork(operation_id=ids[len(begun)], expected_revision=row.revision, expected_assignment_revision=row.assignment_revision)


async def _went_on(work, given) -> bool:
    """Whether work was begun since the answer, by this start or by a person's."""
    attempt, event = AgentWorkAttemptRow, AgentWorkEventRow
    async with work._sf() as session:
        begun = select(attempt.run_id, attempt.status).join(event, (event.work_id == attempt.work_id) & (event.operation_id == attempt.activation_id))
        found = await session.execute(begun.where(attempt.work_id == given.work_id, event.action == "activate", event.revision > given.revision))
        return any(run_id is not None or status in UNRESOLVED for run_id, status in found)
