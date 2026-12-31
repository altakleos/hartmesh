"""What a person reads of a run's and a scheduled task's stored errors.

A run record's ``error`` is read by the console's run list and a waited run's response; a scheduled
run's ``error`` (and the task's ``last_error``) is copied from it. The host writes fixed notes there
that the pages tell in their own words. Anything else is an error's own text: a failed model call's,
in an earlier release (the model provider's words, which can quote a masked key), and an error of
the code around a run, still. A session other than an administrator's reads the host's notes and
the product's model sentences as written, and any other error as none, which the tasks page tells
as a failure it cannot explain. The stored rows are unchanged.
"""

from __future__ import annotations

import re
from typing import Any

from app.gateway.hidden_context import administrator_session
from deerflow.agent_instances.contract import WORKSPACE_OUTCOME_UNVERIFIED, ExecutionUnavailable, LeftConversation, ResidentUnavailable
from deerflow.agents.middlewares.model_length_finish_reason_middleware import interrupted_reply_notice
from deerflow.models.call_failures import CLASSES, is_sentence, scrub, sentence
from deerflow.persistence.scheduled_task_runs.finalization import AGENT_STOP_LAST_ERROR_PREFIX, AUTO_PAUSE_LAST_ERROR, CHECK_FAILURE_CODES, STOPPED_EARLY_ERROR, STOPPED_EARLY_ERRORS
from deerflow.runtime.runs.delivery import DELIVERY_INCOMPLETE_ERROR, DELIVERY_SCAN_INCOMPLETE_ERROR
from deerflow.runtime.runs.manager import LEASE_ORPHAN_RECOVERY_ERROR, STARTUP_ORPHAN_RECOVERY_ERROR
from deerflow.runtime.runs.schemas import MODEL_STREAM_INTERRUPTED_STOP_REASON
from deerflow.runtime.runs.terminal import UNCONFIRMED_ERROR
from deerflow.runtime.runs.worker import FIXED_RUN_ERRORS, STEP_LIMIT_ERROR_PREFIX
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
        *CHECK_FAILURE_CODES,
        "blocked:missing_evidence",
        "blocked:needs_user_input",
        "blocked:run_failed",
        "blocked:external_wait",
        "blocked:goal_not_met_yet",
        "max_continuations_reached",
        "no_progress_detected",
        "token_capped",
        "loop_capped",
        MODEL_STREAM_INTERRUPTED_STOP_REASON,
        interrupted_reply_notice("en-US"),
        interrupted_reply_notice("zh-CN"),
        "recursion_capped",
        "no_verdict",
        # What the product writes for a failed model call that names no model.
        *(sentence(cls, None) for cls in CLASSES),
        # The run's own notes.
        *FIXED_RUN_ERRORS,
        DELIVERY_INCOMPLETE_ERROR,
        DELIVERY_SCAN_INCOMPLETE_ERROR,
        STARTUP_ORPHAN_RECOVERY_ERROR,
        LEASE_ORPHAN_RECOVERY_ERROR,
        UNCONFIRMED_ERROR,
        "Run admission failed before execution.",
        "The operator stopped this reply.",
        # Why the run manager fenced a run its worker no longer owns.
        "A peer terminalized the run before completion data was persisted.",
        "A peer terminalized the run before this worker could persist its outcome.",
        "Run inventory finalization could not be confirmed.",
        "Run output evidence could not be confirmed.",
        "Run prestart output could not be confirmed.",
        "Run startup authority could not be confirmed.",
        "Scheduled run terminal status could not be confirmed after goal cleanup.",
        "Shutdown cancellation could not be confirmed.",
        "Successful completion could not be confirmed in the durable run store.",
        "The active admission lease is missing or expired.",
        "The durable store rejected owned completion metadata.",
        "The durable store rejected this worker's metadata write.",
        "The last confirmed lease expired without a final terminal acknowledgment.",
        "This worker's terminal write was rejected or could not be confirmed.",
        "A previous lease renewal is still unconfirmed.",
        "Lease ownership could not be confirmed before the last confirmed lease expired.",
        "Lease renewal completed after the last confirmed lease had already expired.",
        "Lease renewal exceeded the last confirmed lease deadline.",
        "Lease renewal failed through the last confirmed lease deadline.",
        "The durable store rejected lease renewal for this worker.",
        "The worker exited without an attributable terminal acknowledgment.",
        # An agent's refusals that end its run (``agent_instances.runtime.run_error``).
        ExecutionUnavailable(None).detail,
        ExecutionUnavailable(WORKSPACE_OUTCOME_UNVERIFIED).detail,
        LeftConversation().detail,
    }
)


def _resident_refusals(kind: type) -> list[str]:
    return [refusal for sub in kind.__subclasses__() for refusal in (sub.template, *_resident_refusals(sub))]


# A workspace that cannot admit a run names its agent: ``ResidentUnavailable`` templates, ``{name}`` any one line.
_RESIDENT_REFUSAL = re.compile("|".join("[^\n]{1,200}".join(re.escape(part) for part in template.split("{name}")) for template in sorted(set(_resident_refusals(ResidentUnavailable))) if template))
# The run-time bound writes "the task did not finish within {duration}; ..." (``app/scheduler/run_time_bound.py``).
# A step-limit stop lists the outputs the run made and never presented; chat apps relay it.
_STEP_LIMIT = re.compile(re.escape(STEP_LIMIT_ERROR_PREFIX) + r"(?: \(recursion_limit=\d+\))? before finishing\.(?: Created but not presented: .+\.)? Send a message to continue\.")
_AGENT_STOP = re.compile(re.escape(AGENT_STOP_LAST_ERROR_PREFIX) + r"[a-zA-Z0-9_-]{1,128}")
_TIME_LIMIT = re.compile(r"the task did not finish within \d+ (?:hours?|minutes?|seconds); execution retirement was unconfirmed at timeout")
# The run of a conversation that is gone, as the tasks page reads it (``core/scheduled-tasks/failure.ts``).
_CONVERSATION_GONE = re.compile(r"(?:(?:target |reuse |originating )?conversation|(?:target |reuse )?thread(?: [a-z0-9_-]+)?) (?:is missing|not found|no longer exists)", re.IGNORECASE)


_DISPLAY = re.compile(r"\w(?:[\w .·+,():\[\]-]|(?<=\w)/(?=\w)){0,199}")
_SERVICE_LABEL = re.compile(r"\w(?:[\w &.'’·+,():!\[\]（）【】、，。！：–—-]|(?<=\w)/(?=\w))*")
_DIAGNOSTIC = re.compile(r"\bsk-|\b(?:bearer|error|exception|traceback|authorization|api[_ -]?key|password|secret|token)\b", re.IGNORECASE)


def _approval_note(error: str) -> bool:
    from deerflow.mcp.service_questions import NOBODY_THERE, unattended_error, unattended_stop_reason

    suffix = NOBODY_THERE.removeprefix("{vendor}")
    if not error.endswith(suffix):
        return False
    label = error.removesuffix(suffix)
    # Reconstruct the stored note to enforce the run's vendor length limit.
    return unattended_error(unattended_stop_reason(label)) == error and bool(_SERVICE_LABEL.fullmatch(label)) and not _DIAGNOSTIC.search(label)


def known_error(error: str, *, scheduled: bool = False) -> bool:
    """Whether *error* is one the host writes, which says nothing of what an error held."""
    if error in _NOTES:
        return True
    if scrub(error) != error:
        return False
    if scheduled:
        if error == host_notes.MODEL_UNAVAILABLE:
            return True
        if error.startswith(host_notes.MODEL_REJECTION_PREFIX):
            label = error.removeprefix(host_notes.MODEL_REJECTION_PREFIX)
            return bool(_DISPLAY.fullmatch(label)) and not _DIAGNOSTIC.search(label)
        if _approval_note(error):
            return True
    return error.startswith(UNSCHEDULABLE_ERROR_PREFIX) or is_sentence(error) or any(pattern.fullmatch(error) for pattern in (_STEP_LIMIT, _AGENT_STOP, _TIME_LIMIT, _CONVERSATION_GONE, _RESIDENT_REFUSAL))


def _error(error: Any, *, scheduled: bool = False) -> Any:
    if not isinstance(error, str) or known_error(error, scheduled=scheduled):
        return error
    if scheduled and error.startswith(host_notes.MODEL_REJECTION_PREFIX):
        return host_notes.MODEL_UNAVAILABLE
    return None


def person_view_of_task(request, task: dict[str, Any]) -> dict[str, Any]:
    """*task* with its ``last_error`` and its latest scheduled run's ``error`` as the session reads them."""
    if administrator_session(request):
        return task
    viewed = {**task, "last_error": _error(task.get("last_error"), scheduled=True)} if "last_error" in task else dict(task)
    latest = task.get("latest_scheduled_run")
    if isinstance(latest, dict) and "error" in latest:
        viewed["latest_scheduled_run"] = {**latest, "error": _error(latest["error"], scheduled=True)}
    return viewed


def person_view_of_runs(request, runs: Any) -> Any:
    """A page of scheduled runs, each run's ``error`` as the session reads it."""
    if administrator_session(request) or not isinstance(runs, list):
        return runs
    return [{**run, "error": _error(run["error"], scheduled=True)} if isinstance(run, dict) and "error" in run else run for run in runs]


def person_view_of_run_error(error: str | None, *, administrator: bool) -> str | None:
    """A run record's ``error`` as a session reads it: as stored for an administrator."""
    return error if administrator else _error(error)
