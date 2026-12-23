"""Outcome classification shared by the scheduled-task list and web notices."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import and_, or_

from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.scheduler.host_notes import RUN_ERROR_LEASE_LOST, RUN_ERROR_RESTARTED
from deerflow.utils.time import coerce_iso

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

# Every session of the installation carries the observer under this name: a time
# also ends in transactions that know nothing of the repository.
TIME_OBSERVER = "synth_time_observer"
_HOST_INTERRUPTION_ERRORS = (RUN_ERROR_RESTARTED, RUN_ERROR_LEASE_LOST)
WebNoticeObserver = Callable[["AsyncSession", "ScheduledTaskRow", ScheduledTaskRunRow | None, dict | None], Awaitable[None]]


async def observe_web_notice(
    observer: WebNoticeObserver | None,
    session: AsyncSession,
    task: ScheduledTaskRow | None,
    occurrence: ScheduledTaskRunRow | None,
    previous: dict | None,
) -> None:
    if observer is not None and task is not None and task.web_notice is not previous:
        await observer(session, task, occurrence, previous)


async def time_ended(session: AsyncSession, task: ScheduledTaskRow, time: ScheduledTaskRunRow, piece: ScheduledTaskPieceRow) -> None:
    """Whoever ends a time of a synth's task calls this before the commit; ``set_time_observer`` says who listens."""
    observer = session.info.get(TIME_OBSERVER)
    if observer is not None:
        await observer(session, task, time, piece)


def changes_failure_mark():
    """Manual trials, skips, unmet goals and ordinary Stops leave the mark alone."""
    row = ScheduledTaskRunRow
    return and_(
        row.trigger == "scheduled",
        or_(
            row.status.in_(("success", "failed")),
            and_(row.status == "interrupted", row.error.in_(_HOST_INTERRUPTION_ERRORS)),
        ),
    )


def record_scheduled_run_failure(task: ScheduledTaskRow, run: ScheduledTaskRunRow, *, when: datetime) -> None:
    if run.trigger != "scheduled":
        return
    if run.status == "failed" or (run.status == "interrupted" and run.error in _HOST_INTERRUPTION_ERRORS):
        record_failure(task, when=when)


def _is_synths(task: ScheduledTaskRow) -> bool:
    """A synth's task speaks for itself: no web notice, and so no message made from one."""
    from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE

    return getattr(task, "context_mode", None) == SYNTH_CONTEXT_MODE


def record_failure(task: ScheduledTaskRow, *, when: datetime) -> None:
    if _is_synths(task):
        return
    notice = task.web_notice or {}
    when_iso = coerce_iso(when)
    task.web_notice = {
        **notice,
        "id": uuid.uuid4().hex,
        "failures": notice.get("failures", 0) + 1,
        "last_failure_at": max(when_iso, notice.get("last_failure_at") or when_iso),
    }


def record_pause(task: ScheduledTaskRow, *, reason: str, when: datetime) -> None:
    if _is_synths(task):
        return
    task.web_notice = {
        "failures": 0,
        "last_failure_at": None,
        **(task.web_notice or {}),
        "id": uuid.uuid4().hex,
        "pause": {"reason": reason, "at": coerce_iso(when)},
    }
