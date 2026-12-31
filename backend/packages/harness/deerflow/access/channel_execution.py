"""Match channel requests and answers against the host's admitted scope.

Callers still authorize each operation and check transport and payload shape.
"""

from deerflow.access import run_scope


def thread_for(body, scope):
    if body.get("thread_id") != scope.thread_id or body.get("owner_user_id") != scope.owner_user_id or "agent_instance" not in body:
        return False
    instance = body["agent_instance"]
    if scope.instance_id is not None:
        return type(instance) is dict and instance.get("id") == scope.instance_id
    if instance is not None:
        return False
    metadata = body.get("metadata")
    return type(metadata) is dict and metadata.get("channel_agent_name") == (scope.agent_name or scope.assistant_id) and metadata.get("agent_name") == scope.agent_name


def run_stamps(row, scope):
    """Legacy run rows may lack both stamps. Every stamp present must agree."""
    return all(key not in row or row[key] == scope.owner_user_id for key in ("owner_user_id", "user_id"))


def receipt_for(receipt, scope):
    return receipt.thread_id == scope.thread_id and run_scope.output_for(receipt, scope.owner_user_id)


def accepts_alias(receipt, alias):
    return alias in (None, receipt.assistant_id) or (receipt.agent_name is not None and type(alias) is str and alias.strip().lower().replace("_", "-") == receipt.agent_name)


def publication_for(proof, scope):
    return (proof.publication_id, proof.assistant_id, proof.agent_name) == (scope.publication_id, scope.assistant_id, scope.agent_name)


def output_for(output, scope, run_id):
    return run_scope.output_for(output, scope.owner_user_id) and output.thread_id == scope.thread_id and output.run_id == run_id


def accepts_context(carrier, scope, turn_key):
    """Each nested context of a create request may repeat, but cannot replace, the admitted identity."""
    for key, expected in (
        ("agent_name", scope.agent_name),
        ("assistant_id", scope.assistant_id),
        ("thread_id", scope.thread_id),
        ("user_id", scope.owner_user_id),
        ("owner_user_id", scope.owner_user_id),
        ("connection_id", scope.connection_id),
        ("chat_id", scope.chat_id),
        ("endpoint_id", scope.endpoint_id),
        ("channel_agent_name", scope.agent_name or scope.assistant_id),
        (turn_key, scope.publication_id),
    ):
        if key in carrier and carrier[key] != expected:
            return False
    return not any(key in carrier and carrier[key] is not None for key in ("agent_instance", "agent_instance_id"))
