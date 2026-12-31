"""Access to memories. Call with an authenticated actor and an admitted execution, if any."""

import re

from deerflow.access import synths as agent_access
from deerflow.agent_instances.contract import AgentDenied
from deerflow.config.agents_config import validate_agent_name
from deerflow.config.paths import make_safe_user_id

_INSTANCE_ID = re.compile(r"[0-9a-f]{32}")


def matches_owner(user_id, owner):
    return user_id in (None, owner)


def matches_scope(scope, agent_name, user_id):
    return matches_owner(user_id, scope.actor.subject_id) and agent_name in (None, scope.agent_name)


def request_owner(trusted_owner, fallback):
    """Use the authenticated channel binding, otherwise the effective person."""
    return make_safe_user_id(trusted_owner) if trusted_owner else fallback()


def require_binding(actor, instance_id, execution, *, with_person):
    """Check identity before validating the execution against live state."""
    from deerflow.agent_instances.conversations import AgentExecution

    if with_person and execution is None:
        raise AgentDenied("What a person has with a synth is used by their runs")
    if execution is not None and (not isinstance(execution, AgentExecution) or execution.requester != actor or execution.instance.id != instance_id):
        raise AgentDenied("Memory requires its admitted instance execution")


def require_audience(scope, held):
    """Use the relation read under the instance lock. Management requires ownership."""
    if held is None or (scope.execution is None and not agent_access.manages(held)):
        raise AgentDenied("Instance memory audience changed")


def valid_instance(value):
    return isinstance(value, str) and _INSTANCE_ID.fullmatch(value) is not None


def agent_name_for(agent_name: str | None) -> str | None:
    """A custom agent's one spelling, ``None`` for the main chat; ``ValueError`` for what can name neither."""
    if agent_name is None:
        return None
    spelled = agent_name.lower()
    return None if spelled == "__default__" else validate_agent_name(spelled)


def is_own(name, actor) -> bool:
    """Whether this names a memory of the person who asks, by an agent name the backend accepts."""
    from deerflow.agents.memory.manager import PersonMemoryName

    if not isinstance(name, PersonMemoryName) or name.user_id != actor.subject_id or not isinstance(name.agent_name, str | None):
        return False
    try:
        agent_name_for(name.agent_name)
    except ValueError:
        return False
    return True


def is_theirs_with(name, actor) -> bool:
    """Whether this is what the person who asks has with a synth. Their access to it makes no difference, and nobody else is let in."""
    return name.user_id == actor.subject_id and valid_instance(name.instance_id)
