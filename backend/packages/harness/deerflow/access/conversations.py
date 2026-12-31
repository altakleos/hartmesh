"""Conversation and run filters, including ordinary conversations without a synth."""

from sqlalchemy import and_, or_, select

READABLE = ("active", "suspended")


def read_bound(user_id):
    """SQL for a bound conversation joined to its synth. The caller checks the reader's account."""
    from deerflow.access import synths as agent_access
    from deerflow.access import tasks as task_access
    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceRow

    row = AgentConversationParticipantRow
    here = select(row.user_id).where(row.thread_id == AgentConversationRow.thread_id, row.user_id == user_id, row.left_at.is_(None)).correlate(AgentConversationRow).exists()
    return and_(
        AgentInstanceRow.status.in_(READABLE),
        AgentInstanceRow.home_id.is_not(None),
        agent_access.has_access(user_id),
        or_(and_(AgentConversationRow.kind == "assignment", task_access.reads_of(AgentConversationRow.work_id, user_id)), here),
    )


def wrote_all(runs, person):
    """Proof for a conversation without a recorded owner requires at least one run."""
    return bool(runs) and all(record_of(run, person) for run in runs)


def owned_by(row, user_id):
    """An owner filter on a row or SQL model. Binding and proof are separate."""
    return row.user_id == user_id


def owns(owner, user_id) -> bool:
    """An unclaimed conversation needs proof on the paths that allow it."""
    return owner is not None and owner == user_id


def run_in(run, thread_id, scope) -> bool:
    """After opening the conversation, match the run to it and any narrower requester scope."""
    return run.thread_id == thread_id and (scope is None or requested_by(run, scope))


def requested_by(run, user_id):
    """Requester filter for runs. Also apply the conversation rule where required."""
    return run.user_id == user_id


def may_stop(conversation, run, user_id):
    """After conversation admission. A rollback separately requires the original sender."""
    return conversation.kind != "assignment" or user_id in (run.user_id, conversation.owner_id)


def unclaimed_run(run, thread_id, internal_owner):
    """Internal workers on unclaimed threads must match the original run's owner stamp."""
    return run.thread_id == thread_id and (getattr(run, "user_id", None) or "default") == (internal_owner or "default")


def share_owned_by(share, owner_id):
    """Who may list or revoke a share, independent of who may open the copy."""
    return share.owner_id == owner_id


def record_of(record, user_id):
    """Match a stored personal record, including the source of a published copy."""
    return record.get("user_id") == user_id


def published_from(row, thread_id, publisher):
    return row and row["published_by"] == publisher and row["from_thread_id"] == thread_id


async def may_withdraw(*, auth, request, actor, publisher, administrator, service_for):
    """Withdrawing a copy checks its publisher and shared storage, independent of the original."""
    from deerflow.spaces.contract import Permission

    allowed = bool(auth and auth.has_permission("threads", "delete")) and (actor(request) == publisher or await administrator(request))
    if allowed and (service := service_for(request, "hm.shared")):
        space = await service.resource()
        allowed = space.status == "active" and bool(space.permissions & Permission.EXPORT)
    return allowed
