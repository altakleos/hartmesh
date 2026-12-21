"""What a person reads of a scheduled task's stored errors.

A scheduled run's ``error`` (and the task's ``last_error``) is copied from the run record. The host
writes fixed notes there that the tasks page tells in its own words. Anything else is an error's own
text: a failed model call's, in an earlier release (the model provider's words, which can quote a
masked key), and an error of the code around a run, still. A session other than an administrator's
reads the host's notes and the product's model sentences as written, and any other error as none,
which the page tells as a failure it cannot explain. The stored rows are unchanged.
"""

from __future__ import annotations

import re
from typing import Any

from app.gateway.hidden_context import administrator_session
from deerflow.models.call_failures import CLASSES, NOT_ACCEPTED, sentence
from deerflow.persistence.scheduled_task_runs.finalization import AGENT_STOP_LAST_ERROR_PREFIX, AUTO_PAUSE_LAST_ERROR, STOPPED_EARLY_ERROR, STOPPED_EARLY_ERRORS
from deerflow.scheduler import host_notes
from deerflow.scheduler.schedules import UNSCHEDULABLE_ERROR_PREFIX

_NOTES = frozenset(
    {
        host_notes.RUN_ERROR_RESTARTED,
        host_notes.RUN_ERROR_LEASE_LOST,
        host_notes.RUN_ERROR_QUEUE_TIMEOUT,
        host_notes.RUN_ERROR_PAUSED_WHILE_QUEUED,
        host_notes.RUN_ERROR_DELETED_WHILE_QUEUED,
        host_notes.RUN_ERROR_END_REACHED,
        host_notes.RUN_ERROR_INTERRUPTED,
        STOPPED_EARLY_ERROR,
        *STOPPED_EARLY_ERRORS.values(),
        AUTO_PAUSE_LAST_ERROR,
        # What the product writes for a failed model call that names no model.
        *(sentence(cls, None) for cls in CLASSES),
    }
)
# The run-time bound writes "the task did not finish within {duration}; ..." (``app/scheduler/run_time_bound.py``).
_PREFIXES = (AGENT_STOP_LAST_ERROR_PREFIX, UNSCHEDULABLE_ERROR_PREFIX, "the task did not finish within ")
# Goal outcomes and check failures: lowercase codes (``scheduled_task_access._REASON_CODE``).
_REASON_CODE = re.compile(r"[a-z_]+(:[a-z_]+)?")
# The run of a conversation that is gone, as the tasks page reads it (``core/scheduled-tasks/failure.ts``).
_CONVERSATION_GONE = re.compile(r"(?:(?:target |reuse |originating )?conversation|(?:target |reuse )?thread(?: [a-z0-9_-]+)?) (?:is missing|not found|no longer exists)", re.IGNORECASE)
# The product's sentence for a rejection, which names the model.
_REJECTED = re.compile("[^\n]{1,200}".join(re.escape(part) for part in NOT_ACCEPTED.split("{model}")))


def known_error(error: str) -> bool:
    """Whether *error* is one the host writes, which says nothing of what an error held."""
    return error in _NOTES or error.startswith(_PREFIXES) or bool(_REASON_CODE.fullmatch(error) or _CONVERSATION_GONE.fullmatch(error) or _REJECTED.fullmatch(error))


def _error(error: Any) -> Any:
    return error if not isinstance(error, str) or known_error(error) else None


def person_view_of_task(request, task: dict[str, Any]) -> dict[str, Any]:
    """*task* with its ``last_error`` and its latest scheduled run's ``error`` as the session reads them."""
    if administrator_session(request):
        return task
    viewed = {**task, "last_error": _error(task.get("last_error"))} if "last_error" in task else dict(task)
    latest = task.get("latest_scheduled_run")
    if isinstance(latest, dict) and "error" in latest:
        viewed["latest_scheduled_run"] = {**latest, "error": _error(latest["error"])}
    return viewed


def person_view_of_runs(request, runs: Any) -> Any:
    """A page of scheduled runs, each run's ``error`` as the session reads it."""
    if administrator_session(request) or not isinstance(runs, list):
        return runs
    return [{**run, "error": _error(run["error"])} if isinstance(run, dict) and "error" in run else run for run in runs]
