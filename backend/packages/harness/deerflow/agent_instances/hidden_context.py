"""What the model is given or writes and no person is shown.

A run's checkpoint holds, besides the conversation, the synth's memory as one hidden message and the
reminders the host adds (the date and the like). On a synth's thread many people read the conversation
and only the owner reads the memory, so no answer about such a thread carries them, whoever reads.

Nor does an answer carry the model's thinking (:mod:`deerflow.agent_instances.thinking_view`), which
repeats what the synth remembers. :func:`without_hidden_context` leaves both out.
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, BaseMessage

from deerflow.agent_instances.thinking_view import is_assistant_message, message_without_thinking, without_inline_thinking
from deerflow.agents.middlewares.dynamic_context_middleware import _DYNAMIC_CONTEXT_REMINDER_KEY as REMINDER_KEY

#: What stands under these keys belongs to a tool, whatever its fields are called.
_TOOL_DATA = frozenset({"args", "artifact"})


def is_hidden_context(item: Any) -> bool:
    """Whether a message (serialized or not), or a journal row holding one, is the memory or a reminder.

    Only the host's own flag says so: the memory and every reminder carry it, a message a person sends
    cannot (the Gateway strips it from input), and the id is the sender's to choose, so it proves nothing.
    """
    if isinstance(item, dict):
        extra, held = item.get("additional_kwargs"), item.get("content")
    elif isinstance(item, BaseMessage):
        extra, held = item.additional_kwargs, None
    else:
        return False
    if isinstance(extra, dict) and extra.get(REMINDER_KEY):
        return True
    return is_hidden_context(held)


def without_hidden_context(value: Any, *, thinking: bool = False) -> Any:
    """``value`` with every hidden message left out of every list in it, wherever the list is, and no thinking.

    ``thinking=True`` keeps thinking: it is for what belongs to a tool, which is not a message.
    """
    if isinstance(value, list):
        return [without_hidden_context(item, thinking=thinking) for item in value if not is_hidden_context(item)]
    if isinstance(value, AIMessage) and not thinking:
        # A checkpoint's metadata holds the message objects a step wrote.
        dumped = value.model_dump()
        cleaned = message_without_thinking(dumped)
        return value if cleaned is dumped else cleaned
    if not isinstance(value, dict):
        return value
    if not thinking:
        value = _event_without_thinking(message_without_thinking(value) if is_assistant_message(value) else value)
    return {key: without_hidden_context(item, thinking=thinking or key in _TOOL_DATA) for key, item in value.items()}


def _event_without_thinking(value: dict) -> dict:
    """The two shapes of a run's events that hold a model's words outside a message."""
    # A subagent's step: its answer as plain text.
    if value.get("kind") == "ai" and isinstance(text := value.get("text"), str):
        return {**value, "text": without_inline_thinking(text)}
    # A run's end holds the whole state. A database keeps each message object in it as one string,
    # which nothing can be taken out of, so the messages stay behind: every one is an event of its own.
    if value.get("event_type") == "run.end" and isinstance(content := value.get("content"), dict) and "messages" in content:
        return {**value, "content": {key: item for key, item in content.items() if key != "messages"}}
    return value
