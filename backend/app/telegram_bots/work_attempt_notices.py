"""Terminal Work notices bind settlement, activation and exact run metadata."""

from sqlalchemy import String, and_, cast, exists, select

from app.telegram_bots.attempt_output import attempt_output, output_identity
from app.telegram_bots.attempt_text import FILES_REASONS
from app.telegram_bots.notifications import aware
from app.telegram_bots.producer import ProductSourceRetired
from app.telegram_bots.result_notice_sources import fields
from app.telegram_bots.scheduled_notices import task_title
from app.telegram_bots.settings import format_time
from app.telegram_bots.statement_aliases import aliased
from app.telegram_bots.task_relations import is_told, owns_the_synth
from app.telegram_bots.work_actions import same_body
from app.telegram_bots.work_event_source import event_signature
from app.telegram_bots.work_result_identity import digest
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.work_execution import TIME_LIMIT
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import issuer_key
from deerflow.persistence.user.model import UserRow


def next_time(task, clock):
    """When a task runs next, for its owner to read; nothing while it doesn't. Of a paused synth no message goes out."""
    if clock is None or task.next_run_at is None or task.status not in {"enabled", "running"}:
        return None
    return format_time(aware(task.next_run_at), clock.settings, now=clock.now(), zone=clock.zone, always_day=True)


class AttemptNotice:
    def __init__(self, link, item, *, provider=None, clock=None):
        self.link, self.item, self.provider, self.clock = link, item, provider, clock
        self.timed = timed_tasks.SYNTH_TASKS_READY
        self.route_permissions = frozenset()
        self.no_result = item.payload.get("work_event_intent", {}).get("key") == "attempt.no_result"

    def extend(self, query, activation):
        self.column = len(query.column_descriptions)
        event, attempt = AgentWorkEventRow, AgentWorkAttemptRow
        cause, supervisor = aliased(event), aliased(UserRow)
        intervened = exists(select(cause.id).where(cause.work_id == event.work_id, cause.revision > activation.revision, cause.revision < event.revision, cause.action.in_(("stop", "edit", "cancel"))).correlate(event, activation))
        result = query.add_columns(RunRow, intervened, supervisor.email).outerjoin(RunRow, RunRow.run_id == attempt.run_id).outerjoin(supervisor, supervisor.id == AgentInstanceRow.owner_id)
        if self.no_result:
            result = (
                result.add_columns(AgentConversationRow, ThreadMetaRow, RunEventRow)
                .outerjoin(AgentConversationRow, AgentConversationRow.thread_id == attempt.thread_id)
                .outerjoin(ThreadMetaRow, ThreadMetaRow.thread_id == attempt.thread_id)
                .outerjoin(
                    RunEventRow,
                    and_(
                        RunEventRow.thread_id == attempt.thread_id,
                        RunEventRow.run_id == attempt.run_id,
                        RunEventRow.user_id == attempt.requester_id,
                        cast(RunEventRow.seq, String) == cast(RunRow.kwargs_json["output_evidence"]["event_seq"].as_string(), String),
                    ),
                )
            )
        if self.timed:
            self.time_column = len(result.column_descriptions)
            piece, task = ScheduledTaskPieceRow, ScheduledTaskRow
            result = result.add_columns(piece, task).outerjoin(piece, piece.work_id == event.work_id).outerjoin(task, task.id == piece.task_id)
        return result

    def _time(self, row, attempt, instance):
        """What only work that a time of a task started has to say: the task, its own reason and its next time."""
        piece, task = row[self.time_column : self.time_column + 2] if self.timed else (None, None)
        if piece is None:
            return None
        reason = None
        if attempt.contained_reason == TIME_LIMIT and piece.limit_seconds is not None:
            reason = "limit"
        elif attempt.contained_reason == "lifecycle" or (piece.activation_id == attempt.activation_id and piece.outcome == "paused"):
            # A new brief stops work as a pause does, and may have come with one.
            reason = "paused" if instance.definition_revision == attempt.definition_revision else "changed"
        from app.gateway.synth_worker import STARTS

        # Without any right nothing was read about them.
        blocked = bool(self.route_permissions) and not self.route_permissions.issuperset(STARTS)
        return {"task": task_title(task.title), "reason": reason, "limit": piece.limit_seconds if reason == "limit" else None, "next": next_time(task, self.clock), **({"blocked": True} if blocked else {})}

    def qualify(self, rows, event, work, instance, attempt, activation, intent):
        run, intervened, supervisor = rows[0][self.column : self.column + 3]
        key = intent["key"]
        contained = key == "interrupted"
        expected_status = {"interrupted": "failed", "attempt.failed": "failed", "attempt.no_result": "succeeded", "attempt.stopped_restart": "cancelled"}[key]
        if (
            attempt is None
            or activation is None
            or (attempt.work_id, attempt.activation_id, attempt.status) != (work.id, activation.operation_id, expected_status)
            or not is_told(rows[0][2], self.link.owner_user_id, {attempt.requester_id})
            or attempt.settled_at is None
            or (activation.work_id, activation.instance_id, activation.action) != (work.id, instance.id, "activate")
            or contained
            and (event.actor_kind != "host" or not event.actor_id)
        ):
            raise ProductSourceRetired()
        # Keep the ordinary settlement actor independent of the host's
        # containment identity; neither may be supplied by a human command.
        if not contained and (event.actor_kind, event.actor_id) != ("nonhuman", instance.principal_id):
            raise ProductSourceRetired()
        expected = {"attempt_id": attempt.id, "run_id": attempt.run_id, "status": expected_status}
        if contained:
            expected.update(reason=attempt.contained_reason, attachment_id=attempt.attachment_id)
        if not same_body(event.request, expected) or not contained and attempt.run_id is None:
            raise ProductSourceRetired()
        if run is not None and (
            type(run.metadata_json) is not dict
            or run.operation_kind != "run"
            or (run.run_id, run.thread_id, run.user_id, run.idempotency_key) != (attempt.run_id, attempt.thread_id, attempt.requester_id, "agent-work:" + attempt.id)
            or (run.metadata_json.get("agent_instance_id"), run.metadata_json.get("agent_work_id"), run.metadata_json.get("agent_work_attempt_id")) != (instance.id, work.id, attempt.id)
            or not contained
            # Work that took too long failed, whatever its run made of being stopped.
            and attempt.contained_reason != TIME_LIMIT
            and run.status not in {"attempt.failed": {"error", "timeout"}, "attempt.no_result": {"success"}, "attempt.stopped_restart": {"interrupted", "error", "timeout", "success"}}[key]
        ):
            raise ProductSourceRetired()
        if key == "attempt.stopped_restart" and intervened or key == "attempt.no_result" and (event.result.get("status") != "open" or event.result.get("outcome") is not None or event.result.get("blocker") is not None):
            raise ProductSourceRetired()
        reason = attempt.contained_reason if contained else run.stop_reason if run is not None and key == "attempt.failed" else None
        # Full files are the synth's, so this is about its owner.
        manager = owns_the_synth(rows[0][2])
        user = rows[0][5]
        limited = any(row[7] is not None and row[7].role != "admin" and (not user.oauth_issuer or row[7].issuer == issuer_key(user.oauth_issuer)) for row in rows) if user.oauth_id and user.oauth_provider else False
        thread_id, excerpt = None, None
        if self.no_result:
            binding, thread, output = rows[0][self.column + 3 : self.column + 6]
            if (
                "threads:read" in self.route_permissions
                and binding is not None
                and thread is not None
                and type(attempt.incarnation) is str
                and bool(attempt.incarnation)
                and thread.incarnation == attempt.incarnation
                and task_access.may_show_attempt_output(binding, thread, instance.id, self.link.owner_user_id)
            ):
                thread_id = attempt.thread_id
                if "runs:read" in self.route_permissions:
                    excerpt = attempt_output(run, output)
        values = {
            "name": instance.name,
            "reason": reason,
            "owner": supervisor,
            "reader_is_manager": manager,
            "reader_is_administrator": user.system_role == "admin" and not limited,
            "progress": event.result.get("progress", ""),
            "thread_id": thread_id,
            "open_files": contained and reason in FILES_REASONS or key == "attempt.failed" and reason == "files-full" and manager,
            "excerpt": excerpt,
        }
        if not contained and reason == "recursion_capped":
            # As below: a notice stored with the reason alone keeps its wording.
            values["step_limit"] = True
        if contained and reason == "operator" and values["reader_is_administrator"] and self.provider:
            values["provider"] = self.provider
        elif contained and reason == "operator" and not values["reader_is_administrator"]:
            # Older stored notices must reproduce their original wording.
            values["ask_administrator"] = True
        time = self._time(rows[0], attempt, instance)
        if time is not None:
            values["time"] = time
        signature = digest(
            [
                event_signature(event, None, intent),
                fields(attempt, ("id", "work_id", "activation_id", "requester_id", "run_id", "thread_id", "incarnation", "status", "contained_reason", "attachment_id")),
                fields(run, ("run_id", "thread_id", "user_id", "status", "stop_reason", "idempotency_key", "metadata_json")),
                output_identity(run) if self.no_result else None,
            ]
        )
        return signature, values
