"""Run evidence and producer scope, after admission to the conversation.

Keep the host's incarnation, lease, revision and event-type checks at the
point of use. An absent event stamp is allowed only where explicitly noted.
"""

from sqlalchemy import or_

from deerflow.access import conversations


def output_for(output, user_id):
    return output.owner_user_id == user_id


def output_event(event, receipt):
    """Message and inventory evidence require an exact owner stamp, even on a legacy event."""
    return event.get("thread_id") == receipt.thread_id and event.get("run_id") == receipt.run_id and conversations.record_of(event, receipt.owner_user_id)


def preview_for(proof, run):
    """Only an admitted channel receipt for this requester and thread can carry previews."""
    return proof.get("owner_user_id") == run.user_id and proof.get("thread_id") == run.thread_id


def evidence_events(event, user_id):
    """The journal seal includes events recorded before owner stamps."""
    return or_(conversations.requested_by(event, user_id), event.user_id.is_(None))


def may_seed(owner, user_id):
    """A checkpoint reservation may seed an unowned thread or its own."""
    return owner is None or owner == user_id


def producer_stamp(event, user_id):
    """The host supplies a missing owner, while an explicit stamp must match."""
    return event.get("user_id", user_id) == user_id
