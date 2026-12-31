"""Conversation and run filters, including ordinary conversations without a synth."""

from sqlalchemy import and_, bindparam, column, or_, select

READABLE = ("active", "suspended")


def participant(row, user_id):
    """Current participation in the conversation joined by the caller."""
    return and_(row.user_id == user_id, row.left_at.is_(None))


def history_of(history, owner):
    return history.get("scope") == owner


def request_for(request, user_id):
    return request.get("requester_id") == user_id


def started_by(binding, user_id):
    """SQL for a channel conversation started by the linked account."""
    return binding.requester_id == user_id


def read_bound(user_id):
    """SQL for a bound conversation joined to its synth. The caller checks the reader's account."""
    from deerflow.access import synths as agent_access
    from deerflow.access import tasks as task_access
    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceRow

    row = AgentConversationParticipantRow
    here = select(row.user_id).where(row.thread_id == AgentConversationRow.thread_id, participant(row, user_id)).correlate(AgentConversationRow).exists()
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


def background_task_thread(owner, user_id):
    """MCP allows an unclaimed thread. Match its incarnation and the task owner separately."""
    return or_(owner == user_id, owner.is_(None))


# The SQLite writer lock uses raw SQL to avoid updating the thread timestamp.
# Render the same predicate with a placeholder, never a caller's value.
BACKGROUND_TASK_THREAD_SQL = str(background_task_thread(column("user_id"), bindparam("user_id")))


def only_participant(people, user_id):
    """History includes former participants. An empty history is insufficient."""
    return people == [user_id]


def has_others(people, user_id):
    """Only the last person leaving a conversation can remove it for everyone."""
    return any(person != user_id for person in people)


def same_source(row, expected):
    """Under the import lock, match an ordinary chat's captured owner and incarnation."""
    from deerflow.utils.time import coerce_iso

    return row is not None and (row.user_id, row.incarnation or coerce_iso(row.created_at)) == expected


def inherits_chat_choice(chat, user_id):
    """Before per-person preferences, unowned chats supplied their own model choice."""
    return chat is not None and chat.user_id in (None, user_id)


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


def owner_filter(user_id):
    """Memory-store search filter. An explicit host bypass leaves the search unscoped."""
    return {} if user_id is None else {"user_id": user_id}


def unclaimed_record(record):
    """Under the thread lock, only a missing or null owner can be claimed."""
    return record.get("user_id") is None


def rule_sender(sender_id, user_id):
    """An ordinary project chat can supply unstamped messages or the owner's own.

    The caller checks ownership, membership and visibility and excludes imports,
    channel messages, shared history, summaries and branch seeds.
    """
    return sender_id in (None, user_id)


def record_of(record, user_id):
    """Match a stored personal record, including the source of a published copy."""
    return record.get("user_id") == user_id


def stamped_for(record, user_id):
    """Rows whose contract requires the requester field must still reject malformed records."""
    return record["user_id"] == user_id


def event_for(row, thread_id, run_id, owner):
    """After a scoped read, check the event's run and any returned owner stamp."""
    return row.get("thread_id") == thread_id and row.get("run_id") == run_id and row.get("user_id", owner) == owner


def started_with(binding, user_id, instance_id):
    """A continued copy can reuse only the same person's destination with this synth."""
    return bool(binding and binding["requester_id"] == user_id and binding["id"] == instance_id)


def artifact_owner(request, owner, trusted_owner):
    """After route admission, recheck the owner stamp if the conversation has one."""
    return owner is None or str(owner) in (str(request.state.auth.user.id), trusted_owner(request))


def live_share(share, thread, token_hash, now):
    """Predicates for the public copy and its artifacts, joined to the original thread."""
    return (
        share.token_hash == token_hash,
        share.revoked_at.is_(None),
        share.expires_at > now,
        owned_by(thread, share.owner_id),
        or_(thread.incarnation == share.incarnation, thread.incarnation.is_(None) & share.incarnation.is_(None)),
    )


async def evidence_scope(run, owners, authority):
    """A host reader's requester allowlist, narrowed by current conversation membership."""
    if authority is None or not hasattr(authority, "open_to"):
        return run.user_id.in_(owners)
    return or_(*[and_(requested_by(run, owner), await authority.open_to(owner, run.thread_id)) for owner in sorted(owners)])


def published_from(row, thread_id, publisher):
    return row and row["published_by"] == publisher and row["from_thread_id"] == thread_id


async def alone_since_creation(session, thread_id, user_id):
    """Branching requires that no other person ever participated or contributed a run."""
    from sqlalchemy import exists

    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow as person
    from deerflow.persistence.run.model import RunRow

    another = exists().where(person.thread_id == thread_id, person.user_id != user_id)
    others_run = exists().where(RunRow.thread_id == thread_id, or_(RunRow.user_id.is_(None), RunRow.user_id != user_id))
    return bool(await session.scalar(select(and_(~another, ~others_run))))


async def may_withdraw(*, auth, request, actor, publisher, administrator, service_for):
    """Withdrawing a copy checks its publisher and shared storage, independent of the original."""
    from deerflow.access.files import withdrawal_available

    allowed = bool(auth and auth.has_permission("threads", "delete")) and (actor(request) == publisher or await administrator(request))
    if allowed and (service := service_for(request, "hm.shared")):
        space = await service.resource()
        allowed = withdrawal_available(space)
    return allowed
