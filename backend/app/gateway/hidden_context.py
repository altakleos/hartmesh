"""What a route may return of a synth's thread: never the memory or the reminders the model was given.

``admit_request`` marks the request that reaches a synth's thread; a route that returns the thread's
messages passes what it is about to answer through ``hide_context``, so that every reader of the
thread gets the same answer and only the owner reads the memory, in its own section.
"""

from deerflow.agent_instances.hidden_context import without_hidden_context


def hide_context(request, thread_id, value):
    """``value`` without the hidden messages of a synth's thread; anything else is returned as it is."""
    if getattr(request.state, "agent_conversation_thread_id", None) != thread_id:
        return value
    return without_hidden_context(value)
