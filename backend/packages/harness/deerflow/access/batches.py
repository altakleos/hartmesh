"""Conversation jobs. Check the batch owner separately with conversations.owned_by."""

from deerflow.mcp_scope import THREAD_INCARNATION_CONTEXT_KEY
from deerflow.subagents.batch_scope import is_ordinary_batch_spec, known_agent_batch_scope


def in_thread(batch, thread_id):
    """After an owner-scoped repository read, verify the route's conversation."""
    return batch["thread_id"] == thread_id


def may_replay(existing, *, thread_id, run_id, execution_spec):
    """After the owner and submission key match, a managed job also needs the original run and execution scope."""
    if is_ordinary_batch_spec(existing.execution_spec) and is_ordinary_batch_spec(execution_spec):
        return True
    return (
        existing.thread_id == thread_id
        and existing.run_id == run_id
        and known_agent_batch_scope(existing.execution_spec) is not None
        and known_agent_batch_scope(existing.execution_spec) == known_agent_batch_scope(execution_spec)
        and existing.execution_spec.get(THREAD_INCARNATION_CONTEXT_KEY) == execution_spec.get(THREAD_INCARNATION_CONTEXT_KEY)
    )


def thread_binding(thread, conversation, batch, incarnation, scope):
    """Predicates for the job's original conversation and synth, including its thread incarnation."""
    return thread.thread_id == batch.thread_id, thread.incarnation == incarnation, conversation.instance_id == scope.instance_id


def matching_grant(batch):
    """Recheck the session and conversation captured on submission. Check the live account separately."""
    scope = known_agent_batch_scope(batch.execution_spec)
    doc = batch.continuation_json
    grant = doc.get("grant") if isinstance(doc, dict) else None
    return (
        isinstance(grant, dict)
        and batch.execution_spec.get(THREAD_INCARNATION_CONTEXT_KEY) == doc.get("thread_incarnation")
        and scope is not None
        and grant.get("source") == "session"
        and type(grant.get("token_version")) is int
        and grant["token_version"] == scope.token_version
        and grant.get("principal") == {"oauth_id": scope.oauth_id, "oauth_provider": scope.oauth_provider, "system_role": scope.system_role}
    )
