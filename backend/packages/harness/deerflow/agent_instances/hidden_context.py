"""What the model is given or writes and no person is shown.

A run's checkpoint holds, besides the conversation, the synth's memory as one hidden message and the
reminders the host adds (the date and the like). On a synth's thread many people read the conversation
and only the owner reads the memory, so no answer about such a thread carries them, whoever reads.

Nor does an answer carry the model's thinking (:mod:`deerflow.agent_instances.thinking_view`), which
repeats what the synth remembers, a subagent's included wherever its answer travels.
:func:`without_hidden_context` leaves both out.
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from deerflow.agent_instances.thinking_view import THINKING_CUT_KEY, message_without_thinking
from deerflow.agents.memory.lookups import quiet_old_message
from deerflow.agents.middlewares.dynamic_context_middleware import _DYNAMIC_CONTEXT_REMINDER_KEY as REMINDER_KEY
from deerflow.subagents.status_contract import SUBAGENT_RESULT_BRIEF_KEY, SUBAGENT_STATUS_KEY
from deerflow.utils.messages import REPLIES_DO_NOT_TEACH_CHANNEL
from deerflow.utils.thinking import without_inline_thinking

#: What stands under these keys belongs to a tool, whatever its fields are called.
_TOOL_DATA = frozenset({"args", "artifact"})
_PLAIN = frozenset({str, int, float, bool, type(None)})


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


def keep_stored_answers(messages: list[Any], stored: list[Any]) -> list[Any]:
    """``messages`` written to a synth's conversation, over ``stored``: an answer that is stored stays.

    A reader is given an answer without its thinking. Sent back under its id it would replace the
    stored one, and a model service can refuse the next call without the thinking it signed.
    """
    saved = {message.id: message for message in stored if isinstance(message, BaseMessage) and message.id}
    return [_stored_or_given(message, saved) for message in messages]


def _stored_or_given(message: Any, saved: dict[str, BaseMessage]) -> Any:
    """``message`` as a client wrote it, serialized or not, or the stored one of its id if it is not a person's."""
    if isinstance(message, dict):
        persons, identity = (message.get("type") or message.get("role")) in ("human", "user"), message.get("id")
    else:
        persons, identity = isinstance(message, HumanMessage), getattr(message, "id", None)
    return message if persons or not isinstance(identity, str) else saved.get(identity, message)


def without_hidden_context(value: Any, *, thinking: bool = False) -> Any:
    """``value`` with every hidden message left out of every list in it, wherever the list is, and no thinking.

    ``thinking=True`` keeps thinking: it is for what belongs to a tool, which is not a message.
    """
    if isinstance(value, list):
        return [without_hidden_context(item, thinking=thinking) for item in value if not is_hidden_context(item)]
    if isinstance(value, (AIMessage, ToolMessage)) and not thinking:
        # A checkpoint's metadata holds the message objects a step wrote.
        dumped = value.model_dump()
        cleaned = without_hidden_context(dumped)
        return value if cleaned == dumped else cleaned
    if not isinstance(value, dict):
        return value
    if not thinking:
        value = _without_thinking(quiet_old_message(value))
    # A history holds thousands of plain values; only what can hold a message is walked.
    # That a synth has something of one person's alone is that person's too, so the state's mark of it stays here.
    return {key: item if type(item) in _PLAIN else without_hidden_context(item, thinking=thinking or key in _TOOL_DATA) for key, item in value.items() if thinking or key != REPLIES_DO_NOT_TEACH_CHANNEL}


def _without_thinking(value: dict) -> dict:
    """One dict of an answer without the thinking it holds itself; its own dicts are walked next."""
    value = message_without_thinking(value)
    kind = value.get("type")
    # A subagent's answer: in the result of the tool that ran it, beside it, and in what reports its end.
    if kind == "tool" and isinstance(extra := value.get("additional_kwargs"), dict) and SUBAGENT_STATUS_KEY in extra:
        value = {**value, "content": _words(value.get("content"))}
    # A window of a stored report is JSON that nothing can be taken out of: one read before reports
    # were cleaned may hold thinking, so none of it is shown.
    if kind == "tool" and value.get("name") == "read_batch_result" and not (value.get("additional_kwargs") or {}).get(THINKING_CUT_KEY):
        value = {**value, "content": ""}
    if kind in ("task_completed", "task_failed") and "result" in value:
        value = {**value, "result": _words(value["result"])}
    for key in ("result_brief", SUBAGENT_RESULT_BRIEF_KEY):
        if isinstance(value.get(key), str):
            value = {**value, key: without_inline_thinking(value[key])}
    # A subagent's step: its answer as plain text.
    if value.get("kind") == "ai" and isinstance(text := value.get("text"), str):
        return {**value, "text": without_inline_thinking(text)}
    event, content = value.get("event_type"), value.get("content")
    if event == "subagent.end" and isinstance(content, dict) and "result" in content:
        return {**value, "content": {**content, "result": _words(content["result"])}}
    # A run's end holds the whole state. A database keeps each message object in it as one string,
    # which nothing can be taken out of, so the messages stay behind: every one is an event of its own.
    if event == "run.end" and isinstance(content, dict) and "messages" in content:
        return {**value, "content": {key: item for key, item in content.items() if key != "messages"}}
    return value


def _words(content: Any) -> Any:
    """Text a subagent's model wrote, as a string or in text blocks."""
    if isinstance(content, str):
        return without_inline_thinking(content)
    if isinstance(content, list):
        return [{**block, "text": without_inline_thinking(block["text"])} if isinstance(block, dict) and isinstance(block.get("text"), str) else _words(block) for block in content]
    return content
