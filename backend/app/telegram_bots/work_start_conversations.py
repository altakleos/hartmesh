"""Starts that earlier releases saved with a second, recovered conversation.

Every attempt of an assignment now runs in the assignment's own conversation, so
nothing is added here: a saved Start and its child are read, shown, closed and
kept as long as their messages need them.
"""

import hashlib
import json
from collections.abc import Mapping

from sqlalchemy import select

from app.telegram_bots.acts import _snapshot
from app.telegram_bots.work_actions import _ACT_SCOPE, same_body, thaw
from deerflow.agent_instances.work import UNRESOLVED
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow
from deerflow.persistence.telegram_bots.model import TelegramActRow

CONVERSATION_REFUSALS = frozenset({"conversation-changed", "conversation-mismatch", "space-changed"})


def context_child_id(identity):
    return hashlib.sha256((identity + ":conversation").encode()).hexdigest()[:32]


def names_conversation(act):
    """Whether this saved Start named the conversation it would run in."""
    return act.kind in {"activate", "activate_context"} and isinstance(act.body, Mapping) and "thread_id" in act.body


def source_signature(root):
    continuation = thaw(root.continuation) or {}
    origin = {key: value for key, value in continuation.items() if key not in {"activation_retry", "start_context_recovery", "activation_context"}}
    return hashlib.sha256(json.dumps([root.id, [getattr(root, key) for key in _ACT_SCOPE], root.first_attempt_at.isoformat(), thaw(root.body), origin], sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def context_plan(root):
    marker = root.continuation.get("activation_context") if isinstance(root.continuation, Mapping) else None
    if (
        root.kind != "activate"
        or not isinstance(marker, Mapping)
        or set(marker) != {"version", "child_id", "reason", "source_signature", "answered_attempt", "authorized_at", "phase"}
        or type(marker["version"]) is not int
        or marker["version"] != 1
        or marker["authorized_at"] != root.first_attempt_at.isoformat()
        or marker["phase"] not in {"planning", "staged", "ended"}
        or marker["child_id"] != context_child_id(root.id)
        or marker["reason"] not in CONVERSATION_REFUSALS
        or type(marker["answered_attempt"]) is not int
        or marker["answered_attempt"] != root.attempts
        or marker["answered_attempt"] < 1
        or marker["source_signature"] != source_signature(root)
        or tuple(root.operation_ids) != (marker["child_id"],)
    ):
        raise ValueError("invalid-activation-context")
    return marker


def require_context_child(root, child):
    from app.telegram_bots.work_actions import request_for

    marker = context_plan(root)
    request_for(child.kind, child.body, identity=child.id)
    expected = {**thaw(root.body), "operation_id": child.id, "thread_id": child.body.get("thread_id")}
    if (
        child.kind != "activate_context"
        or marker["phase"] not in {"staged", "ended"}
        or child.id != marker["child_id"]
        or child.body.get("thread_id") == root.body.get("thread_id")
        or not same_body(expected, child.body)
        or any(getattr(root, key) != getattr(child, key) for key in _ACT_SCOPE if key != "kind")
        or child.first_attempt_at != root.first_attempt_at
        or child.operation_ids
        or not same_body((child.continuation or {}).get("activation_context_parent"), {"version": 1, "root_id": root.id, "source_signature": marker["source_signature"]})
    ):
        raise ValueError("invalid-activation-context-child")


async def operation_absent(session, identity):
    # Global operation ownership: a conflicting foreign Work must also hold it.
    attempt = await session.scalar(select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.activation_id == identity).limit(1))
    event = await session.scalar(select(AgentWorkEventRow.id).where(AgentWorkEventRow.operation_id == identity).limit(1))
    return attempt is None and event is None


async def fence_context_child(writer, root, *, now):
    """The caller's binding writer fences both generations atomically."""
    if not root.operation_ids and "activation_context" not in (root.continuation or {}):
        return False
    marker = context_plan(_snapshot(root))
    child = await writer.get(TelegramActRow, marker["child_id"], with_for_update=True, populate_existing=True)
    if child is None:
        return False
    require_context_child(_snapshot(root), _snapshot(child))
    reserved = await writer.scalar(select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.activation_id == child.id).limit(1))
    if child.cancel_requested_at is None:
        child.cancel_requested_at = child.updated_at = now
    if child.state != "done":
        conclusive = reserved is None and (not child.attempts or child.state in {"waiting", "refused", "conflict"})
        child.state, child.reason = ("refused", "cancelled") if conclusive else ("uncertain", "cancel-unconfirmed")
        if conclusive:
            root.continuation = {**thaw(root.continuation), "activation_context": {**thaw(marker), "phase": "ended"}}
    await writer.flush()
    return reserved is not None or child.state == "uncertain"


def qualify_child_operation(child, event, attempt, *, allow_absent=False):
    if allow_absent and event is None and attempt is None:
        return
    if (
        event is None
        or attempt is None
        or (event.instance_id, event.work_id, event.operation_id, event.action, event.actor_kind, event.actor_id) != (child.instance_id, child.work_id, child.id, "activate", "human", child.owner_user_id)
        or not same_body(event.request, child.body)
        or (attempt.work_id, attempt.activation_id, attempt.requester_id, attempt.thread_id) != (child.work_id, child.id, child.owner_user_id, child.body["thread_id"])
        or not same_body(attempt.request, child.body)
    ):
        raise ValueError("invalid-activation-context-operation")


def qualify_context_receipt(root, child, event, attempt, receipt):
    require_context_child(root, child)
    qualify_child_operation(child, event, attempt)
    if (
        attempt.run_id is None
        and attempt.status in UNRESOLVED
        or not isinstance(receipt, Mapping)
        or receipt.get("id") != child.work_id
        or receipt.get("instance_id") != child.instance_id
        or not same_body(receipt.get("activation_receipt"), {"operation_id": child.id, "attempt_id": attempt.id})
    ):
        raise ValueError("invalid-activation-context-receipt")


async def close_saved_start(acts, act):
    """Close a Start saved with a conversation, without sending it and without a child.

    While an attempt it was admitted to is unresolved, only the host may settle
    that attempt, so the Start waits for it and is then closed the same way.
    """
    if act.state == "done" or act.state in {"refused", "conflict"} and not _context_open(act):
        return act
    async with acts.outbox._writer(act.link_id) as (writer, _link):
        row = await writer.get(TelegramActRow, act.id, with_for_update=True, populate_existing=True)
        if row is None or any(getattr(row, key) != getattr(act, key) for key in _ACT_SCOPE) or not same_body(row.body, act.body):
            raise ValueError("unsupported-work-act")
        if row.state == "done" or row.state in {"refused", "conflict"} and not _context_open(row):
            return _snapshot(row)
        child = await writer.get(TelegramActRow, context_child_id(row.id), with_for_update=True, populate_existing=True) if row.kind == "activate" else None
        ids = [row.id] + ([child.id] if child is not None else [])
        waits = await writer.scalar(select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.activation_id.in_(ids), AgentWorkAttemptRow.status.in_(UNRESOLVED)).limit(1))
        now = acts.outbox.clock()
        for member in (row, child):
            if member is None or member.state in {"done", "refused", "conflict"}:
                continue
            member.state, member.reason, member.updated_at = "uncertain" if waits else "refused", "conversation-changed", now
        if not waits and _context_open(row):
            row.continuation = {**thaw(row.continuation), "activation_context": {**thaw(row.continuation["activation_context"]), "phase": "ended"}}
            row.updated_at = now
        await writer.flush()
        return _snapshot(row)


def _context_open(act):
    marker = act.continuation.get("activation_context") if isinstance(act.continuation, Mapping) else None
    return isinstance(marker, Mapping) and marker.get("phase") in {"planning", "staged"}
