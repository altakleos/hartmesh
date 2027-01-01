"""Private contribution positions on the original journal and participant rows."""

from hashlib import sha256

from sqlalchemy import func, select

from deerflow.access import conversations as access
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.run.model import RunRow
from deerflow.runtime.events.message_identity import message_identity
from deerflow.utils.messages import SENDER_ID_KEY, SENDER_KIND_KEY, SENDER_KIND_PERSON


def displayed_turn(message, metadata):
    """A person's or assistant's displayed turn, even when it only carries files."""
    from deerflow.agent_instances.hidden_context import is_hidden_context

    if not isinstance(message, dict) or (message.get("type") or message.get("role")) not in ("human", "user", "ai", "assistant"):
        return False
    extra = message.get("additional_kwargs") or {}
    return (
        isinstance(extra, dict)
        and not extra.get("hide_from_ui")
        and not is_hidden_context(message)
        and message.get("name") not in ("summary", "loop_warning", "todo_reminder", "todo_completion_reminder")
        and not str((metadata or {}).get("caller", "")).startswith(("middleware:", "subagent:"))
    )


def _identity(message):
    identity = message_identity(message)
    return sha256(identity.encode()).hexdigest() if identity else None


async def contribute(session, row, message):
    """Called under the event writer fence. Seed writers never enter this path.

    A sender stamp must agree with the server's run owner. Replacements and
    repeats inherit the first position, including NULL for pre-upgrade turns.
    """
    if row.event_type != "llm.human.input" or row.category != "message" or not isinstance(message, dict) or message.get("type") != "human":
        return
    extra = message.get("additional_kwargs")
    if not isinstance(extra, dict) or not row.user_id or not access.owns(extra.get(SENDER_ID_KEY), row.user_id) or not displayed_turn(message, row.event_metadata):
        return
    if extra.get(SENDER_KIND_KEY, SENDER_KIND_PERSON) != SENDER_KIND_PERSON:
        return
    run = await session.get(RunRow, row.run_id)
    if not run or run.thread_id != row.thread_id or not access.requested_by(run, row.user_id) or run.origin_kind not in (None, "im_channel") or run.operation_kind != "run":
        return
    key = _identity(message)
    if not key:
        return
    row.contribution_key = key
    metadata = run.metadata_json or {}
    source = metadata.get("regenerate_from_run_id")
    if source and metadata.get("replay_kind") == "edit":
        key = _identity({"type": "human", "id": metadata.get("edit_from_message_id")})
        if not key:
            return
    prior = select(RunEventRow.colleague_seq).where(RunEventRow.thread_id == row.thread_id, RunEventRow.contribution_key == key, access.requested_by(RunEventRow, row.user_id)).order_by(RunEventRow.seq).limit(1)
    previous = (await session.execute(prior)).one_or_none()
    if previous:
        row.colleague_seq = previous[0]
    elif not source:
        row.colleague_seq = row.seq


async def high_water(session, thread_id):
    return int(await session.scalar(select(func.max(RunEventRow.seq)).where(RunEventRow.thread_id == thread_id)) or 0)


async def replay_versions(session, ids):
    # Edits and regenerations can change visibility without changing the journal.
    if not ids:
        return {}
    source = RunRow.metadata_json["regenerate_from_run_id"].as_string()
    query = select(RunRow.thread_id, func.max(RunRow.change_seq), func.count()).where(RunRow.thread_id.in_(ids), source.is_not(None), source != "").group_by(RunRow.thread_id)
    return {thread: (version, count) for thread, version, count in await session.execute(query)}


async def latest_change(session, thread_id, user_id):
    return int(await session.scalar(select(func.max(RunRow.change_seq)).where(RunRow.thread_id == thread_id, access.requested_by(RunRow, user_id))) or 0)
