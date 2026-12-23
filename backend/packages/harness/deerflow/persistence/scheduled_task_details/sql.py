"""Read what stands beside a synth's tasks and their times.

Both rows are written where the row they belong to is written:
``ScheduledTaskRepository.create`` and ``ScheduledTaskRunRepository.create``.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.persistence.scheduled_task_details.model import ScheduledTaskActRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.utils.time import coerce_iso

_DETAIL_TIMES = ("given_at", "off_at", "withdrawn_at", "results_from", "opened_at")
_PIECE_TIMES = ("due_at", "first_at", "last_at", "limit_at")


def _as_dict(row: Any, times: tuple[str, ...]) -> dict[str, Any]:
    data = row.to_dict()
    return data | {key: coerce_iso(data[key]) for key in times if data[key] is not None}


async def first_answer(session: AsyncSession, *, instance_id: str, operation_id: str, actor_id: str, action: str, request: dict, task_id: str | None = None) -> dict | None:
    """The answer this act got when it was done, or None if it was not done yet.

    Ask before looking at the task's revision, which the act itself has moved.
    """
    from deerflow.agent_instances.contract import AgentConflict

    act = await session.get(ScheduledTaskActRow, (instance_id, operation_id))
    if act is None:
        return None
    if (act.actor_id, act.action, act.request) != (actor_id, action, request) or task_id not in (None, act.task_id):
        raise AgentConflict("Operation identity belongs to another actor, task or request", reason="operation-mismatch")
    return act.result


async def keep_act(session: AsyncSession, *, instance_id: str, operation_id: str, actor_id: str, action: str, request: dict, task_id: str, result: dict) -> None:
    """Keep an act and its answer in the transaction that does it.

    Sent twice at once, the second fails with ``IntegrityError`` and does nothing.
    """
    session.add(ScheduledTaskActRow(instance_id=instance_id, operation_id=operation_id, task_id=task_id, actor_id=actor_id, action=action, request=request, result=result))
    await session.flush()


class ScheduledTaskDetailsRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def get(self, task_id: str) -> dict[str, Any] | None:
        async with self._sf() as session:
            row = await session.get(ScheduledTaskDetailsRow, task_id)
            return _as_dict(row, _DETAIL_TIMES) if row is not None else None

    async def words_beside(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The assistant's ``tasks``, each with when it is done and whether a person typed its name."""
        details = ScheduledTaskDetailsRow
        async with self._sf() as session:
            rows = await session.execute(select(details.task_id, details.done_when, details.own_name).where(details.task_id.in_([task["id"] for task in tasks])))
            beside = {task_id: {"done_when": done_when, "own_name": own_name} for task_id, done_when, own_name in rows}
        return [{**task, **beside.get(task["id"], {"done_when": None, "own_name": True})} for task in tasks]

    async def get_time(self, occurrence_id: str) -> dict[str, Any] | None:
        async with self._sf() as session:
            row = await session.get(ScheduledTaskPieceRow, occurrence_id)
            return _as_dict(row, _PIECE_TIMES) if row is not None else None

    async def list_waiting(self) -> list[dict[str, Any]]:
        """Every synth's time in the queue with the synth it is for, oldest first.

        So that whoever starts them can tell the queue which to leave out.
        """
        details, piece, run = ScheduledTaskDetailsRow, ScheduledTaskPieceRow, ScheduledTaskRunRow
        stmt = select(piece, details.instance_id).join(run, run.id == piece.occurrence_id).join(details, details.task_id == piece.task_id).where(run.status == "queued").order_by(run.created_at, run.id)
        async with self._sf() as session:
            return [{**_as_dict(row, _PIECE_TIMES), "instance_id": instance_id} for row, instance_id in (await session.execute(stmt)).all()]
