"""Outcome classification shared by the scheduled-task list and web notices."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import and_, or_

from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.scheduler.host_notes import RUN_ERROR_LEASE_LOST, RUN_ERROR_RESTARTED
from deerflow.utils.time import coerce_iso

if TYPE_CHECKING:
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

_HOST_INTERRUPTION_ERRORS = (RUN_ERROR_RESTARTED, RUN_ERROR_LEASE_LOST)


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


def record_failure(task: ScheduledTaskRow, *, when: datetime) -> None:
    notice = task.web_notice or {}
    when_iso = coerce_iso(when)
    task.web_notice = {
        **notice,
        "id": uuid.uuid4().hex,
        "failures": notice.get("failures", 0) + 1,
        "last_failure_at": max(when_iso, notice.get("last_failure_at") or when_iso),
    }


def record_pause(task: ScheduledTaskRow, *, reason: str, when: datetime) -> None:
    task.web_notice = {
        "failures": 0,
        "last_failure_at": None,
        **(task.web_notice or {}),
        "id": uuid.uuid4().hex,
        "pause": {"reason": reason, "at": coerce_iso(when)},
    }
