"""A press that only the account's own permissions refuse is answered with that, whoever owns the synth."""

from app.telegram_bots.authority import ceilings
from app.telegram_bots.work_views import START_PERMISSIONS
from deerflow.access import synths as agent_access
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow

# Buttons on a question: its views, and the answer, decision, acceptance or request for changes they lead to.
QUESTION_PRESSES = frozenset(
    {
        "hi_choice",
        "hi_answer",
        "hi_cant_open",
        "hi_cannot",
        "decide_choice",
        "decide_own",
        "decide_note",
        "decide_confirm",
        "accept_open",
        "accept_confirm",
        "changes_open",
        "changes_confirm",
        "answer_yes",
        "voice_save_answer",
        "prompt_reopen",
        "digest_item",
        "reveal",
        "back",
    }
)
# What writes the answer and then starts the work again needs the permission to start as well, and has its own sentence.
RESUME_PRESSES = frozenset({"decide_confirm_resume", "voice_save_resume"})
# Presses whose person is told the synth is not available when they have no access to it.
ACCESS_PRESSES = QUESTION_PRESSES | RESUME_PRESSES | {"assign_from_suggestion"}
# What a press that ends running work needs, whichever question or assignment it is on.
STOP_PRESSES = {"stop_answer": frozenset({"runs:cancel"}), "stop_which": frozenset({"runs:cancel"})}
# Replies that a refusal for another reason gives, which the missing permission replaces.
REPLACEABLE = frozenset({"stale.not_waiting", "tap.failed", "denied.respond", "denied.decide", "denied.accept", "denied.changes", "denied.other", "denied.not_giver", "denied.permission", "denied.start"})


async def resume_refusal(reader, link, work_id):
    """The sentence for a Confirm and resume that cannot start the assignment now, by the first thing in its way."""
    from app.telegram_bots.work_execution_readiness import current_execution_failure
    from app.telegram_bots.work_view_reads import WorkViewsReader
    from deerflow.agent_instances.contract import AgentDenied
    from deerflow.agent_instances.work import UNRESOLVED

    try:
        detail = await WorkViewsReader(work=reader.work, authority=reader.authority, links=reader.links, clock=reader.clock).detail(link, work_id)
    except AgentDenied:
        return "access.agent_off"
    record, attempt = detail.record, detail.record.get("attempt") or {}
    if not START_PERMISSIONS.issubset(detail.held):
        return "denied.start"
    if record["needs_mandate_reconciliation"]:
        return "start.brief_changed"
    if detail.lifecycle_pending:
        return "start.settings_changing"
    if attempt.get("status") in {"starting", "running"} or record.get("activation_pending"):
        return "start.already"
    if attempt.get("status") in UNRESOLVED:
        return "start.not_settled"
    if record["status"] in {"completed", "cancelled"}:
        return "start.closed"
    if record["status"] == "submitted":
        return "start.needs_review"
    if not record["execution_available"]:
        failure = await current_execution_failure(reader, link)
        return failure.text_key if failure is not None else "unavailable.fix"
    # Nothing stands in the way now: what was offered has since changed, and pressing again cannot bring it back.
    return "stale.not_waiting"


async def _standing(services, link, row):
    """Whether this button is about a question of this synth that still waits for its answer."""
    async with services.outbox.sessions() as reader:
        request_id = row.target_id if row.target_kind == "request" else None
        if request_id is None and row.target_kind == "outbox":
            parent = await reader.get(TelegramOutboxRow, row.target_id)
            request_id = parent.request_id if parent is not None else None
        request = await reader.get(HumanInputRequestRow, request_id) if request_id is not None else None
        if request is None or request.instance_id != link.agent_ref or request.state != "pending":
            return False
        instance = await reader.get(AgentInstanceRow, link.agent_ref)
        return instance is not None and instance.status == "active" and await agent_access.access(reader, instance.id, link.owner_user_id) is not None


async def permission_denial(services, link, row):
    """The sentence for a press that the account's permissions refuse and nothing else does, or None.

    A question that still waits, put to a person who has access to the synth, is answered, decided,
    accepted or sent back only by an account that may write; ending a run needs the permission to cancel.
    A press whose action was already admitted is answered by that action's receipt, never from here.
    """
    resume = row.kind in RESUME_PRESSES
    if row.payload.get("work_action_id") is not None:
        return None
    if row.kind in STOP_PRESSES:
        needed = STOP_PRESSES[row.kind]
    elif (resume or row.kind in QUESTION_PRESSES) and link.agent_kind == "instance":
        needed = START_PERMISSIONS if resume else frozenset({"agents:write"})
    else:
        return None
    try:
        held = await ceilings(link.owner_user_id)
        # Without the permission to read, the person is told the synth is not available instead.
        if "agents:read" not in held or needed <= held:
            return None
        if row.kind not in STOP_PRESSES and not await _standing(services, link, row):
            return None
    except Exception:
        # What cannot be read decides nothing here: the press goes on to the answers that read it again.
        return None
    return "denied.start" if resume else "denied.permission"
