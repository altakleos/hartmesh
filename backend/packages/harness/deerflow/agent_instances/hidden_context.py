"""Messages the model is given and no person is shown.

A run's checkpoint holds, besides the conversation, the synth's memory as one hidden message and the
reminders the host adds (the date and the like). On a synth's thread many people read the conversation
and only the owner reads the memory, so no answer about such a thread carries them, whoever reads.
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import BaseMessage

from deerflow.agents.middlewares.dynamic_context_middleware import _DYNAMIC_CONTEXT_REMINDER_KEY as REMINDER_KEY

MEMORY_ID_SUFFIX = "__memory"


def is_hidden_context(item: Any) -> bool:
    """Whether a message (serialized or not), or a journal row holding one, is the memory or a reminder."""
    if isinstance(item, dict):
        message_id, extra, held = item.get("id"), item.get("additional_kwargs"), item.get("content")
    elif isinstance(item, BaseMessage):
        message_id, extra, held = item.id, item.additional_kwargs, None
    else:
        return False
    if isinstance(message_id, str) and message_id.endswith(MEMORY_ID_SUFFIX):
        return True
    if isinstance(extra, dict) and extra.get(REMINDER_KEY):
        return True
    return is_hidden_context(held)


def without_hidden_context(value: Any) -> Any:
    """``value`` with every hidden message left out of every list in it, wherever the list is."""
    if isinstance(value, list):
        return [without_hidden_context(item) for item in value if not is_hidden_context(item)]
    if isinstance(value, dict):
        return {key: without_hidden_context(item) for key, item in value.items()}
    return value
