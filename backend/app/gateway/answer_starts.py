"""Lets a task of a synth go on with the answer of somebody who does not have it in hand.

Whoever has it in hand answers and then starts the work themselves. Of anybody
else the answer is all they give, so the host starts it: as the work of
whoever has it in hand, by their rights and limits. The start has its id from
the answer. So the same answer sent again, or a process that ended in between,
starts the work once.

The work inherits nothing of the request or the chat the answer came from:
everything bound there is about the person who answered.

What cannot start keeps the answer, and waits for "Resume" from that person.

Known limit: a process that ends between the answer and its start leaves the
same. Nothing looks for such answers later; only the same answer sent again, or
"Resume", lets the work go on.
"""

import asyncio
import logging
from contextvars import Context
from types import SimpleNamespace

from sqlalchemy import select

from app.gateway.work_execution import activate_work
from app.telegram_bots.authority import internal_request, require
from deerflow.agent_instances import task_access, timed_tasks
from deerflow.agent_instances.work import UNRESOLVED
from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.agent_instances.work_files import derived
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.runtime.user_context import bind_authenticated_user, set_current_user
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

RIGHTS = ("agents:read", "agents:write", "runs:create")
# The work that asked may still be ending when somebody is quick. In seconds.
PATIENCE = (0.5, 1, 2, 3)
# Its end is a change of the task as well. After one a person made, ``_next`` starts nothing.
_ENDING = frozenset({"attempt-running", "attempt-unsettled", "work-changed"})
pause = asyncio.sleep


async def answer(request, work, *, actor, instance_id, operation_id, save) -> dict:
    """What ``save`` answers, and for somebody without the task in hand whether the work goes on and, if not, for whom it waits."""

    async def perform():
        value = await save()
        return {**value, **await go_on(request.app, work, actor=actor, instance_id=instance_id or value["instance_id"], operation_id=operation_id)}

    # Whoever answered may be gone before the start: it is not left between the two.
    return await await_drained(perform())


async def go_on(app, work, *, actor, instance_id, operation_id) -> dict:
    """After an answer or a decision was saved under this id. Says nothing to whoever has the task in hand."""
    if not timed_tasks.SYNTH_TASKS_READY:
        return {}
    event = AgentWorkEventRow
    async with work._sf() as session:
        given = await session.scalar(select(event).where(event.instance_id == instance_id, event.operation_id == operation_id))
        held = await task_access.standing(session, given.work_id)
    if held.holder_id == actor.subject_id:
        return {}
    for seconds in (*PATIENCE, None):
        start = await _next(work, given)
        if start is None or held.holder_id is None:
            break
        try:
            await asyncio.create_task(_start_as(app, held.holder_id, given, start), context=Context())
            break
        except Exception as exc:
            reason = getattr(exc, "reason", None)
            if reason not in _ENDING or seconds is None:
                logger.info("Task %s does not go on with the answer it was given: %s", given.work_id, reason or type(exc).__name__)
                break
            await pause(seconds)
    if await _went_on(work, given):
        return {"started": True}
    async with work._sf() as session:
        return {"started": False, "waits_for": (await task_access.standing(session, given.work_id)).holder_id}


async def _start_as(app, holder_id, given, start) -> None:
    """In a context of its own. It is their work, but they are not here: nobody signed in for it."""
    set_current_user(SimpleNamespace(id=holder_id))
    with bind_authenticated_user(None):
        await require(holder_id, *RIGHTS)
        await activate_work(internal_request(app, holder_id), instance_id=given.instance_id, work_id=given.work_id, body=start)


def _start_id(given) -> str:
    return derived("go-on-with-an-answer", given.id)


async def _next(work, given) -> ActivateWork | None:
    """The start to ask for, or None if there is one already or a person has done something with the task since."""
    attempt, event = AgentWorkAttemptRow, AgentWorkEventRow
    async with work._sf() as session:
        begun = await session.scalar(select(attempt).where(attempt.work_id == given.work_id, attempt.activation_id == _start_id(given)))
        if begun is not None:
            # Cut off before its run: exactly the same start again finds it.
            return ActivateWork.model_validate(begun.request) if begun.run_id is None and begun.status in UNRESOLVED else None
        # The row first: what a person does after this read is refused as a change, what they did before it is found below.
        row = await session.get(AgentWorkRow, given.work_id)
        start = ActivateWork(operation_id=_start_id(given), expected_revision=row.revision, expected_assignment_revision=row.assignment_revision)
        since = select(event.id).where(event.work_id == given.work_id, event.revision > given.revision, event.actor_kind == "human")
        return None if await session.scalar(since.limit(1)) is not None else start


async def _went_on(work, given) -> bool:
    """Whether work was begun since the answer, by this start or by a person's."""
    attempt, event = AgentWorkAttemptRow, AgentWorkEventRow
    async with work._sf() as session:
        begun = select(attempt.run_id, attempt.status).join(event, (event.work_id == attempt.work_id) & (event.operation_id == attempt.activation_id))
        found = await session.execute(begun.where(attempt.work_id == given.work_id, event.action == "activate", event.revision > given.revision))
        return any(run_id is not None or status in UNRESOLVED for run_id, status in found)
