"""What a route may return of a thread's messages.

Never the memory or the reminders the model was given, on a synth's thread: ``admit_request`` marks
the request that reaches a synth's thread; a route that returns the thread's messages passes what it
is about to answer through ``hide_context``, so that every reader of the thread gets the same answer
and only the owner reads the memory, in its own section.

And, to any session but an administrator's, nothing a failed model call's message kept of the error
itself (``call_failures.person_view_of_messages``): an earlier release stored the model provider's
own words there.

Nor, on anybody's thread, what an earlier release saved of a lookup in memory.
"""

from deerflow.agent_instances.hidden_context import without_hidden_context
from deerflow.agents.memory.lookups import quiet_old_lookups
from deerflow.models.call_failures import person_view_of_messages
from deerflow.utils.thinking import with_shown_thinking


def hide_context(request, thread_id, value):
    """``value`` without the hidden messages of a synth's thread, and as a person reads it unless an administrator asks."""
    if getattr(getattr(request, "state", None), "agent_conversation_thread_id", None) == thread_id:
        value = without_hidden_context(value)
    value = with_shown_thinking(quiet_old_lookups(value))
    return value if administrator_session(request) else person_view_of_messages(value)


def administrator_session(request) -> bool:
    """Whether the session is an administrator's own, as ``deps.is_admin_user`` decides it.

    Read from the user the auth middleware put on the request; a request it did not reach, or a
    personal access token, reads as a person, which is the narrower view.
    """
    from app.gateway.auth_disabled import AUTH_SOURCE_PAT

    state = getattr(request, "state", None)
    if getattr(state, "auth_source", None) == AUTH_SOURCE_PAT:
        return False
    return getattr(getattr(state, "user", None), "system_role", None) == "admin"
