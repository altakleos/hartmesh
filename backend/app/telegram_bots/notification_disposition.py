"""Close only conclusively superseded, still-unmaterialized intents."""

from sqlalchemy import select

from app.telegram_bots.attention_authority import _SCOPE
from app.telegram_bots.producer import _item
from app.telegram_bots.task_relations import TaskUnread, has_in_hand, relation_to
from app.telegram_bots.work_status_text import STATUS_KEYS
from deerflow.agent_instances import agent_access, task_access, timed_tasks
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow


async def unread(writer, row) -> bool:
    """Whether a message is about a task that its reader may not read, or gathers one about such a task."""
    works = {row.work_id}
    if row.class_ == "digest":
        works = set(await writer.scalars(select(TelegramOutboxRow.work_id).where(TelegramOutboxRow.link_id == row.link_id, TelegramOutboxRow.payload["digest_id"].as_string() == row.id)))
    works.discard(None)
    readable = select(AgentWorkRow.id).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id).where(AgentWorkRow.id.in_(works), task_access.reads(row.owner_user_id))
    return bool(works - set(await writer.scalars(readable)))


async def retire_anothers_task(outbox, link, item, *, available):
    """End a message that was never prepared, once it is not for this reader any more: they may not read its task, or somebody else has it."""
    if not timed_tasks.SYNTH_TASKS_READY or not available() or item.work_id is None or item.state != "pending" or item.parts:
        return False
    async with outbox._writer(link.id) as (writer, binding):
        if not available() or binding is None or any(getattr(binding, key) != getattr(link, key) for key in _SCOPE):
            return False
        row = await writer.get(TelegramOutboxRow, item.id, with_for_update=True, populate_existing=True)
        if row is None or _item(row) != item or any(getattr(row, key) is not None for key in ("claim_owner", "claim_id", "claimed_at")):
            return False
        try:
            held = await relation_to(writer, row.work_id, link.owner_user_id, await agent_access.access(writer, link.agent_ref, link.owner_user_id))
        except TaskUnread:
            theirs = False
        else:
            key = (row.payload.get("work_event_intent") or {}).get("key")
            theirs = has_in_hand(held) or row.class_ not in {"result", "interrupt", "info", "reminder"} and key != "review.ready"
        if theirs or not available():
            return False
        row.state, row.skip_reason, row.closed_at = "skipped", "no-access", outbox.clock()
        return True


async def retire_obsolete_question(outbox, link, item, *, available):
    intent = item.payload.get("work_event_intent")
    if (
        not available()
        or type(intent) is not dict
        or type(intent.get("version")) is not int
        or intent["version"] != 1
        or intent.get("key") not in {"ask.info", "ask.decision", "review.ready"}
        or item.class_ != "question"
        or item.dedupe_key != f"event:{item.event_id}:question"
        or item.state != "pending"
        or item.parts
        or any(type(intent.get(key)) is not int or intent[key] < 1 for key in ("request_revision", "assignment_revision"))
    ):
        return False
    async with outbox._writer(link.id) as (writer, binding):
        if not available() or binding is None or any(getattr(binding, key) != getattr(link, key) for key in _SCOPE):
            return False
        row = await writer.get(TelegramOutboxRow, item.id, with_for_update=True, populate_existing=True)
        if row is None or _item(row) != item or any(getattr(row, key) is not None for key in ("claim_owner", "claim_id", "claimed_at")):
            return False
        facts = (
            await writer.execute(
                select(HumanInputRequestRow, AgentWorkRow)
                .join(AgentWorkRow, AgentWorkRow.id == HumanInputRequestRow.work_id)
                .where(HumanInputRequestRow.id == row.request_id, AgentWorkRow.id == row.work_id, HumanInputRequestRow.instance_id == link.agent_ref, AgentWorkRow.instance_id == link.agent_ref)
            )
        ).first()
        if facts is None:
            return False  # Missing or unreadable evidence is not a conclusive disposition.
        request, work = facts
        obsolete = request.state in {"answered", "closed"} or request.request_revision > intent["request_revision"] or request.assignment_revision > intent["assignment_revision"] or work.assignment_revision > intent["assignment_revision"]
        if not obsolete or not available():
            return False
        row.state, row.skip_reason, row.closed_at = "skipped", "superseded", outbox.clock()
        return True


async def retire_obsolete_status(outbox, link, item, *, available):
    """A status change is an edit of the attempt's one status message; without that message, or once it shows this, nothing is left to send."""
    intent = item.payload.get("work_event_intent")
    if (
        not available()
        or type(intent) is not dict
        or intent.get("key") not in STATUS_KEYS
        or type(intent.get("attempt_id")) is not str
        or item.class_ != "progress"
        or item.dedupe_key != f"edit:{item.event_id}"
        or item.state != "pending"
        or item.parts
    ):
        return False
    async with outbox._writer(link.id) as (writer, binding):
        if not available() or binding is None or any(getattr(binding, key) != getattr(link, key) for key in _SCOPE):
            return False
        row = await writer.get(TelegramOutboxRow, item.id, with_for_update=True, populate_existing=True)
        if row is None or _item(row) != item or any(getattr(row, key) is not None for key in ("claim_owner", "claim_id", "claimed_at")):
            return False
        # The start of the attempt was projected before this event, so a missing message is not one still to come.
        parent = await writer.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.link_id == link.id, TelegramOutboxRow.dedupe_key == "progress:" + intent["attempt_id"]))
        if parent is not None and parent.state != "skipped":
            shown = parent.payload.get("status_acked_revision")
            revision = await writer.scalar(select(AgentWorkRow.revision).where(AgentWorkRow.id == row.work_id, AgentWorkRow.instance_id == link.agent_ref))
            if parent.state != "sent" or type(shown) is not int or revision is None or shown < revision:
                return False
        if not available():
            return False
        row.state, row.skip_reason, row.closed_at = "skipped", "superseded", outbox.clock()
        return True
