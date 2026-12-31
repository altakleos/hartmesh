"""Fixed ordinary-chat outcomes from correlated host evidence, never wording."""

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType

from app.channels.execution import ChannelExecutionProtocolError, ChannelExecutionScope
from app.channels.execution_client import ValidatedRun
from app.channels.outcomes import CreationRefusal, validate_creation_refusal
from app.channels.run_errors import MODEL_FAILURE
from app.gateway.channel_execution import ChannelExecutionReceipt, receipt_from_run_kwargs
from deerflow.agent_instances.contract import WORKSPACE_OUTCOME_UNVERIFIED
from deerflow.runtime.runs.terminal import MODEL_REFUSED_STOP_REASON

logger = logging.getLogger(__name__)

# Limits and refused keys end the run with MODEL_REFUSED_STOP_REASON: no model could answer.
RUN_STOP_REASONS: Mapping[str, str] = MappingProxyType(
    {"sandbox_capacity_exceeded": "busy.queued", "files-full": "chat.files_full", "orphan_recovered": "refused.interrupted", "gateway_stopped": "chat.restarted", MODEL_REFUSED_STOP_REASON: "error.model_unanswered"}
)
INSTANCE_RUN_STOP_REASONS: Mapping[str, str] = MappingProxyType(
    {
        "busy": "busy.queued",
        "starting-elsewhere": "busy.starting_elsewhere",
        "run-limit": "busy.two_conversations",
        "restarting": "refused.restarting",
        "storage-busy": "refused.files_busy",
        "start-failed": "start.ws_failed",
        "files-full": "refused.files_full",
        "network-request-expired": "net.expired",
    }
)
# Why a saved action was refused for who the person is. "grant-required" and
# "not-visible" are the reasons actions saved by earlier releases carry.
ACCESS_REASONS = frozenset({"denied", "ceiling", "unavailable", "not-owner", "ownerless", "grant-required", "not-visible", "agent-not-active", "not-giver"})
CAPACITY_KEYS = frozenset({"busy.queued", "busy.thread", "busy.starting_elsewhere", "busy.two_conversations"})
STORAGE_REFERENCE_WORDS: Mapping[str, str] = MappingProxyType(
    {
        "disk-too-small": "disk-too-small",
        "storage-pool-missing": "storage-missing",
        "inventory-unreadable": "storage-unreadable",
        "host-unqualified": "server-not-ready",
        "admission-failed": "server-check-failed",
        "host-replaced": "server-moved",
        "space-unverified": "files-unchecked",
    }
)


@dataclass(frozen=True)
class TurnFailure:
    text_key: str
    retry_later: bool = False
    command_uncertain: bool = False

    @property
    def unexplained(self):
        return self.text_key == "error.generic" and not self.command_uncertain


def _refuse():
    raise ChannelExecutionProtocolError() from None


async def read_error_evidence(run, scope, facade):
    """Enrich only an unclassified error, using its original facade: an instance's host facts first, then its failed model call."""
    if run is None or run.row.get("status") != "error":
        return run
    failure = classify_run(run, scope)
    if not failure.unexplained and failure.text_key != "net.unapplied":
        return run
    if scope.instance_id is not None:
        run = replace(run, error_evidence=await facade.get_run_error(run.row["run_id"]))
        if not classify_run(run, scope).unexplained:
            return run
    if run.row.get("stop_reason") is not None:
        # Stopped for a reason of its own, which no failed model call gives.
        return run
    try:
        model_failure = await facade.get_run_model_failure(run.row["run_id"])
    except asyncio.CancelledError:
        raise
    except Exception as error:
        # Only the wording depends on it: an unread failure keeps the general sentence.
        logger.warning("Could not read how run %s failed (%s); it is told the general sentence", run.row["run_id"], type(error).__name__)
        return run
    return run if model_failure is None else replace(run, error_evidence=model_failure)


def failure_values(run, scope):
    """The values a run's failure sentence needs: the model a rejection names."""
    from app.channels.run_errors import MODEL_FAILURE, run_error_model, validate_run_error

    if type(run) is not ValidatedRun or run.error_evidence is None:
        return {}
    facts = validate_run_error(run.error_evidence, scope, run.row["run_id"])
    if facts["name"] != MODEL_FAILURE or facts["reason"] != "rejected_request":
        return {}
    return {"model": run_error_model(run.error_evidence, scope, run.row["run_id"])}


def classify_run(run: ValidatedRun, scope: ChannelExecutionScope) -> TurnFailure | None:
    from app.channels.run_errors import validate_run_error

    try:
        facts = validate_run_error(run.error_evidence, scope, run.row["run_id"]) if type(run) is ValidatedRun and run.error_evidence is not None else None
        return _classify_run(run, scope, facts)
    except Exception:
        _refuse()


def classify_saved_run(run, scope, saved_error):
    """Saved server facts select wording without issuing a live capability."""
    from app.channels.run_errors import validate_saved_run_error

    return _classify_run(run, scope, validate_saved_run_error(saved_error, scope, run.row["run_id"]))


def _classify_run(run: ValidatedRun, scope: ChannelExecutionScope, facts=None) -> TurnFailure | None:
    """Classify a terminal snapshot already read for this exact publication.

    This selects product wording; the controller still owns current authority,
    the retry deadline, fresh publication allocation and once-only completion.
    """
    try:
        if type(run) is not ValidatedRun or type(scope) is not ChannelExecutionScope or scope.assistant_id != "lead_agent" or type(run.receipt) is not ChannelExecutionReceipt:
            _refuse()
        row, proof = run.row, run.receipt
        if (
            not isinstance(row, Mapping)
            or type(row.get("run_id")) is not str
            or not row["run_id"]
            or row.get("thread_id") != scope.thread_id
            or any(key in row and row[key] != scope.owner_user_id for key in ("user_id", "owner_user_id"))
            or (proof.owner_user_id, proof.thread_id, proof.publication_id, proof.assistant_id, proof.agent_name) != (scope.owner_user_id, scope.thread_id, scope.publication_id, scope.assistant_id, scope.agent_name)
            or receipt_from_run_kwargs(row.get("kwargs")) != proof
            or not isinstance(row.get("metadata"), Mapping)
            or row["metadata"].get("channel_turn_id") != scope.publication_id
        ):
            _refuse()
        alias = row.get("assistant_id")
        if alias not in (None, scope.assistant_id) and (scope.agent_name is None or type(alias) is not str or alias.strip().lower().replace("_", "-") != scope.agent_name):
            _refuse()
        status, reason = row.get("status"), row.get("stop_reason")
        if type(status) is not str or status not in {"success", "error", "timeout", "interrupted"} or reason is not None and type(reason) is not str:
            _refuse()
        if status == "success":
            return None
        if status in {"interrupted", "error"} and scope.instance_id is not None and reason == "network-allow-unapplied":
            if status == "error" and facts is not None and (facts["name"], facts["reason"]) == ("ResidentInterrupted", "operator"):
                return TurnFailure("refused.interrupted")
            return TurnFailure("net.unapplied")
        if reason in {"orphan_recovered", "gateway_stopped"}:
            return TurnFailure(RUN_STOP_REASONS[reason])
        if status == "error" and scope.instance_id is not None and reason in INSTANCE_RUN_STOP_REASONS:
            key = INSTANCE_RUN_STOP_REASONS[reason]
            return TurnFailure(key, key in CAPACITY_KEYS)
        if status == "error" and reason in RUN_STOP_REASONS:
            return TurnFailure(RUN_STOP_REASONS[reason], reason == "sandbox_capacity_exceeded")
        if status == "error" and facts is not None and facts["name"] == MODEL_FAILURE:
            # The sentence the web shows for the class the run recorded.
            return TurnFailure("error.model_rejected" if facts["reason"] == "rejected_request" else "error.model_unanswered")
        if status == "error" and scope.instance_id is not None and facts is not None:
            if (facts["name"], facts["reason"], facts["cause"]) == ("ExecutionUnavailable", "execution-unavailable", WORKSPACE_OUTCOME_UNVERIFIED):
                return TurnFailure("error.generic", command_uncertain=True)
            if facts["name"] == "ResidentInterrupted":
                return TurnFailure({"lifecycle": "refused.interrupted_manager", "storage-recovery": "refused.interrupted_recovery"}.get(facts["reason"], "refused.interrupted"))
            if (facts["name"], facts["reason"]) in {("NotOwner", "not-owner"), ("Ownerless", "ownerless")}:
                return TurnFailure("net.blocked_ask")
        # An externally interrupted run is not evidence of this chat's Stop.
        # Explicit original-turn Stop has its separate owned completion path.
        return TurnFailure("error.generic")
    except Exception:
        _refuse()


def classify_creation_refusal(proof: CreationRefusal, scope: ChannelExecutionScope) -> TurnFailure:
    """Only the captured original host refusal may select thread waiting."""
    if type(scope) is not ChannelExecutionScope or scope.assistant_id != "lead_agent":
        _refuse()
    from app.telegram_bots.instance_refusals import RecheckedCreationRefusal, validate_rechecked_refusal

    if type(proof) is RecheckedCreationRefusal:
        failure = validate_rechecked_refusal(proof, scope)
        return TurnFailure(failure.text_key, failure.retry_later)
    code = validate_creation_refusal(proof, scope)
    if code == "network_expired":
        return TurnFailure("net.expired")
    if code == "no_model":
        return TurnFailure("error.no_model")
    return TurnFailure("busy.thread", True)


WORK_DENIALS: Mapping[str, str] = MappingProxyType({"respond": "denied.respond", "decide": "denied.decide", "accept": "denied.accept", "changes_requested": "denied.changes"})
READER_FORMS: Mapping[str, tuple[str, str]] = MappingProxyType(
    {
        "refused.files_full": ("refused.files_full", "refused.files_full_ask"),
        "file.files_full": ("file.files_full", "file.files_full_ask"),
        "ask.cant_saved": ("ask.cant_saved_manager", "ask.cant_saved"),
    }
)


def key_for_reader(key, permissions):
    from app.telegram_bots.task_relations import has_in_hand, owns_the_synth

    forms = READER_FORMS.get(key)
    # An answer to a question of a task is whoever's the task is; full files are the synth's.
    theirs = has_in_hand if key == "ask.cant_saved" else owns_the_synth
    return forms[0 if theirs(permissions) else 1] if forms else key


def text_key_for(kind, exc):
    """Classify a saved Work call's refusal; unknown outcomes are never failures.

    Routing conflicts need a separate current-request read to choose refresh.
    This function neither authorizes a retry nor inspects exception sentences.
    """
    from app.telegram_bots.authority import AccessOff, CeilingRefused
    from deerflow.agent_instances.contract import AgentConflict, AgentDenied, Refusal

    # What the account may do is not who owns the synth: neither of these names the owner.
    if isinstance(exc, CeilingRefused):
        return "denied.permission"
    if isinstance(exc, AccessOff):
        return "access.agent_off"
    if isinstance(exc, (AgentDenied, AgentConflict, Refusal)):
        reason = exc.reason
        if reason == "actions-paused" and kind in {"decide", "accept"}:
            return "link.limited"
        if reason == "attempt-unresolved":
            return "decide.wait" if kind in {"decide", "accept"} else "tap.failed"
        if reason == "already-answered":
            return "stale.changed_resend"
        if reason == "not-giver":
            return "denied.not_giver"
        if reason in {"not-owner", "ownerless"}:
            return WORK_DENIALS.get(kind, "denied.other")
    if isinstance(exc, AgentDenied):
        return WORK_DENIALS.get(kind, "denied.other")
    if isinstance(exc, AgentConflict):
        return "stale.changed_resend" if kind in {"respond", "decide", "accept", "changes_requested"} else "tap.failed"
    if isinstance(exc, Refusal):
        return "tap.failed"
    return "act.unconfirmed"
