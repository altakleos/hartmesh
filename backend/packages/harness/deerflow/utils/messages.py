from __future__ import annotations

import re
from collections.abc import Mapping
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

from langchain_core.messages import HumanMessage

from deerflow.utils.thinking import without_shown_thinking

ORIGINAL_USER_CONTENT_KEY = "original_user_content"
SHARED_HISTORY_KEY = "shared_history"
_UPLOAD_PREAMBLE = re.compile(r"<(current_uploads|uploaded_files)>[\s\S]*?</\1>\s*")
SUMMARY_MESSAGE_NAME = "summary"

#: Server-owned stamp of who sent a message of a synth's conversation: the
#: person's id, and the name the screens showed for them when they sent it.
SENDER_ID_KEY = "sender_id"
SENDER_NAME_KEY = "sender_name"

#: Server-owned time at which the Gateway accepted a human message (UTC, ISO 8601).
#: ``None``: it repeats a message that has no time. Without the key, the host put
#: the message into the conversation beside a run's input, a client wrote it with a
#: state, or it is from before messages carried a time.
ACCEPTED_AT_KEY = "accepted_at"

#: Server-owned stamp of who sent a human message of a run's input, and under the
#: same key in the run's context. Only ``person`` marks a person's own words:
#: ``host`` is what the host or an extension wrote and started, ``stranger`` a
#: comment from GitHub, and ``unknown`` what cannot be told. Without the key: a
#: note the host put beside the input, or a message from before the stamp.
SENDER_KIND_KEY = "sender_kind"
SENDER_KIND_PERSON = "person"
SENDER_KIND_HOST = "host"
SENDER_KIND_STRANGER = "stranger"
SENDER_KIND_UNKNOWN = "unknown"
SENDER_KINDS = frozenset({SENDER_KIND_PERSON, SENDER_KIND_HOST, SENDER_KIND_STRANGER, SENDER_KIND_UNKNOWN})
SUBAGENT_RESULT_MESSAGE_NAME = "subagent-result"
SUBTASK_INSTRUCTION_KEY = "subtask_instruction"

#: Server-owned mark the Gateway stamps on an untrusted caller's message when it
#: carries a framework marker (``hide_from_ui``, a ``summary`` name) that would
#: otherwise make the input guardrail skip it.  The marker keeps doing its
#: presentation job — those messages stay hidden from the transcript — while this
#: tells :func:`requires_input_sanitization` the content still came from outside
#: the trust boundary.  Stripping the marker instead would unhide three
#: legitimate frontend senders (quoted context, sidecar context, agent save).
UNTRUSTED_INPUT_KEY = "untrusted_input"

#: Server-owned mark on history copied in from someone else's conversation; the
#: value names the source (``"share"``).  The model still sees the copied turns,
#: but memory capture skips them: the importer did not say them, and extraction
#: would otherwise record the other person's statements as the importer's facts.
IMPORTED_HISTORY_KEY = "deerflow_imported_history"

#: Server-owned thread-state channel set on a thread whose history was copied
#: from someone else's conversation; the value names the source (``"share"``).
#: It lives in state rather than thread metadata so that every checkpoint, a
#: compacted head and a branch carry it: compaction removes the copied messages
#: and their marks, and memory capture must still know the thread is a copy.
IMPORTED_HISTORY_CHANNEL = "imported_history"

#: :data:`IMPORTED_HISTORY_CHANNEL` value for a copy whose copied turns could
#: not be told apart from the owner's: the history the import wrote is no longer
#: readable. Memory capture skips such a thread rather than guess.
IMPORTED_HISTORY_UNRESOLVED = "unresolved"


#: State channel, server-owned. True once a run of a synth here was given something of
#: what it has with the person of this conversation alone. A reply can repeat that, so
#: from then on the synth's own memory learns here only from what people write. It is
#: written before the reply that could, and lives in state for the reasons above; whoever
#: joins later changes nothing.
REPLIES_DO_NOT_TEACH_CHANNEL = "replies_do_not_teach"


def replies_teach(state: Mapping) -> bool:
    return not state.get(REPLIES_DO_NOT_TEACH_CHANNEL)


def accepted_time(value: Any) -> datetime | None:
    """The moment a value under :data:`ACCEPTED_AT_KEY` names, in UTC, or ``None``."""
    try:
        moment = datetime.fromisoformat(value)
        return moment.astimezone(UTC) if moment.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def _is_imported_message(message: object) -> bool:
    kwargs = message.get("additional_kwargs") if isinstance(message, Mapping) else getattr(message, "additional_kwargs", None)
    return isinstance(kwargs, Mapping) and (SHARED_HISTORY_KEY in kwargs or bool(kwargs.get(IMPORTED_HISTORY_KEY)))


def without_imported_history(messages: list[Any]) -> list[Any]:
    """Drop copied turns marked by either the original or current Gateway."""
    return [message for message in messages if not _is_imported_message(message)]


def imported_history_source(state: Mapping) -> str | None:
    """Preserve a copy's durable source, including when its last marked turns disappear."""
    source = state.get(IMPORTED_HISTORY_CHANNEL)
    if isinstance(source, str) and source:
        return source
    messages = state.get("messages")
    if isinstance(messages, (list, tuple)) and any(_is_imported_message(message) for message in messages):
        return "share"
    return None


#: Mark on queued memory copies, never on graph state: the conversation they
#: come from continues history copied from someone else. An assistant reply can
#: restate that person's details, so extraction must not read them as the user's.
FOLLOWS_IMPORTED_HISTORY_KEY = "deerflow_follows_imported_history"


def own_messages_for_memory(messages: list[Any], imported_history: object = None, replies: bool = True) -> list[Any]:
    """Drop imported history and mark the remaining copies when the thread is a copy.

    *imported_history* is the thread's :data:`IMPORTED_HISTORY_CHANNEL` value.
    The thread also counts as a copy when a message carries the import mark,
    which covers state written before the channel existed. Nothing is
    returned for :data:`IMPORTED_HISTORY_UNRESOLVED`. Without *replies* only what
    people wrote is left (:func:`replies_teach`), with no such mark: this is no copy.
    """
    if imported_history == IMPORTED_HISTORY_UNRESOLVED:
        return []
    own = without_shown_thinking(without_imported_history(messages))
    is_copy = len(own) != len(messages) or bool(imported_history)
    if not is_copy:
        return [message for message in own if not is_failure_notice(message) and (replies or is_real_user_message(message))]
    # A reply or compaction summary can repeat the other person’s details.
    # Only a newly authored user turn can contribute personal memory in a copy.
    return [message.model_copy(update={"additional_kwargs": {**message.additional_kwargs, FOLLOWS_IMPORTED_HISTORY_KEY: True}}) for message in own if is_real_user_message(message)]


#: Suffix ``DynamicContextMiddleware``'s ID-swap gives the real user message; the
#: reminder SystemMessage takes the original id so ``add_messages`` can replace it
#: in place.  It lives here rather than beside the middleware because the message
#: identity rule in ``deerflow.runtime.events.message_identity`` needs it too, and
#: importing the middleware from there closes a cycle
#: (middleware -> deerflow.runtime -> worker -> events -> middleware).
INJECTED_USER_MESSAGE_ID_SUFFIX = "__user"


def strip_injected_user_message_id_suffix(message_id: str | None) -> str | None:
    """Return the id *message_id* had before the reminder ID-swap.

    Replaying a persisted user turn must feed the graph the id the client
    originally sent: a ``{id}__user`` message is skipped as an injection target,
    so replaying one into a state that has no reminder yet silently drops the
    date and memory block for that turn.
    """

    if isinstance(message_id, str) and message_id.endswith(INJECTED_USER_MESSAGE_ID_SUFFIX):
        return message_id[: -len(INJECTED_USER_MESSAGE_ID_SUFFIX)] or message_id
    return message_id


def is_unfinished_tool_reply(message: Any) -> bool:
    """A checkpoint or journal can hold either the original call or its guarded replacement."""

    def field(name: str) -> Any:
        return message.get(name) if isinstance(message, Mapping) else getattr(message, name, None)

    extra = field("additional_kwargs") or {}
    metadata = field("response_metadata") or {}
    if not isinstance(extra, Mapping) or not isinstance(metadata, Mapping):
        return True
    if field("tool_calls") or field("invalid_tool_calls") or field("tool_call_chunks") or extra.get("tool_calls") or extra.get("function_call"):
        return True
    content = field("content")
    if isinstance(content, list) and any(isinstance(block, Mapping) and block.get("type") in ("tool_call", "tool_call_chunk", "function_call", "custom_tool_call", "tool_use") for block in content):
        return True
    # The length or safety guard may have classified an incomplete Responses
    # event more precisely. Preserve its policy on a sanitized reply.
    termination = extra.get("model_length_termination")
    if isinstance(termination, Mapping):
        return termination.get("detector") == "stream_truncated_tool_call"
    if extra.get("safety_termination"):
        return False
    return metadata.get("stream_truncated") is True or metadata.get("finish_reason") in ("tool_calls", "function_call") or metadata.get("stop_reason") == "tool_use"


def _content_block_text(block: Any) -> str | None:
    if isinstance(block, str):
        return block
    if isinstance(block, Mapping) and isinstance(text := block.get("text"), str):
        return text
    return None


def message_content_to_text(content: Any) -> str:
    """Extract text from LangChain message content shapes."""
    if content is None:
        # ``str(None)`` is the truthy literal ``"None"``, so a content-less message
        # would survive every downstream ``text if text else ...`` fallback and be
        # reported as a real answer.
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(text for block in content if (text := _content_block_text(block)))
    return str(content)


def message_to_text(message: Any, *, text_attribute_fallback: bool = False) -> str:
    """Extract display text from a whole message (``BaseMessage`` or dict-shaped).

    Reads ``content`` from either an attribute (``BaseMessage``) or a mapping key
    (``run_events`` rows are dicts), then walks the mixed ``content`` shapes:
    plain string; a list of string / ``{"text": ...}`` / nested ``{"content": ...}``
    blocks joined without a separator; or a mapping with a ``text``/``content`` key.
    Set ``text_attribute_fallback=True`` to fall back to ``message.text`` when
    content yields nothing (matches ``RunJournal._message_text``).

    Unlike :func:`message_content_to_text` (which takes raw ``content`` and joins
    list blocks with newlines), this keeps the no-separator join and the broader
    shape handling that several call sites had each reimplemented.
    """
    content = message.get("content") if isinstance(message, Mapping) else getattr(message, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, Mapping):
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
                else:
                    nested = block.get("content")
                    if isinstance(nested, str):
                        parts.append(nested)
        return "".join(parts)
    if isinstance(content, Mapping):
        for key in ("text", "content"):
            value = content.get(key)
            if isinstance(value, str):
                return value
    if text_attribute_fallback:
        text = getattr(message, "text", None)
        if isinstance(text, str):
            return text
    return ""


def prompt_block_text(block: Any) -> str | None:
    """Read user prompt text, excluding attachments such as text-plain documents."""
    if isinstance(block, Mapping) and block.get("type") not in (None, "text", "input_text"):
        return None
    return _content_block_text(block)


def get_original_user_content_text(content: Any, additional_kwargs: Mapping[str, Any] | None = None) -> str:
    """Return pre-middleware user text when available, otherwise content text."""
    original_content = (additional_kwargs or {}).get(ORIGINAL_USER_CONTENT_KEY)
    if isinstance(original_content, str):
        return original_content
    if isinstance(content, list):
        return "\n".join(text for block in content if (text := prompt_block_text(block)))
    return message_content_to_text(content)


class FramedUserText(str):
    """Request-local framing provenance and original text for the run journal.

    Serializing the string drops its original value and its framing provenance.
    Callers cannot establish either by supplying text that resembles a frame.
    ``injected`` marks an upload preamble, which the server added and the user
    did not write.
    """

    def __new__(cls, value: str, original: str, injected: bool = False):
        instance = super().__new__(cls, value)
        instance.original = original
        instance.injected = injected
        return instance

    def __getnewargs__(self) -> tuple[str, str, bool]:
        return str(self), self.original, self.injected


def split_upload_preamble(content: str | list, original: str | None) -> tuple[str | list, str | list]:
    """Split off an upload preamble confirmed by the saved original text."""
    if isinstance(original, str):
        if isinstance(content, str):
            prefix = content.removesuffix(original)
            if content.endswith(original) and (match := _UPLOAD_PREAMBLE.match(prefix)) and match.end() == len(prefix):
                return prefix, original
        elif content:
            first = prompt_block_text(content[0])
            if first and (match := _UPLOAD_PREAMBLE.match(first)) and match.end() == len(first):
                remainder = content[1:]
                raw = [_unframe_user_block(block) for block in remainder]
                if original in (get_original_user_content_text(raw), message_content_to_text(raw)):
                    return content[:1], remainder
    return ("" if isinstance(content, str) else []), content


def _unframe_user_block(block: Any) -> Any:
    if isinstance(block, FramedUserText):
        return block.original
    if isinstance(block, Mapping) and isinstance(text := block.get("text"), FramedUserText):
        return {**block, "text": text.original}
    return block


def resolve_original_user_content(content: Any, original: Any) -> tuple[Any, str]:
    """Resolve raw message blocks and the editable prompt for history and replay."""
    if not isinstance(original, str):
        return content, get_original_user_content_text(content)
    if isinstance(content, (str, list)):
        _, content = split_upload_preamble(content, original)
    if isinstance(content, list) and original == message_content_to_text(content):
        # Legacy upload markers included plaintext document bodies.
        return content, get_original_user_content_text(content)
    return content, original


def replace_content_blocks_text(blocks: list, text: str) -> list:
    """Replace all text at its first position and retain non-text blocks in order."""
    result = []
    replaced = False
    for block in blocks:
        if prompt_block_text(block) is None:
            result.append(block)
        elif not replaced:
            result.append(text if isinstance(block, str) else {**block, "type": "text", "text": text})
            replaced = True
    if not replaced:
        result.insert(0, {"type": "text", "text": text})
    return result


def restore_original_human_message(message: HumanMessage) -> HumanMessage:
    """Build the UI-facing copy of a model-sanitized human message.

    Input middleware intentionally keeps the original user text in
    ``additional_kwargs`` while replacing the model-facing text with transport
    wrappers and other context.  Run-event history must persist the original
    text without mutating the message that is actually sent to the model.

    Request-local frames retain each block's original text. Older checkpoints
    can have a flattened prompt, and use the saved text to restore it.
    """
    original_content = message.additional_kwargs.get(ORIGINAL_USER_CONTENT_KEY)
    if not isinstance(original_content, str):
        return message

    additional_kwargs = dict(message.additional_kwargs)
    additional_kwargs.pop(ORIGINAL_USER_CONTENT_KEY, None)

    content = message.content
    if isinstance(content, list):
        # A sender label may occupy a request-only block on an image-only turn.
        content = [block for block in content if not (isinstance(text := prompt_block_text(block), FramedUserText) and not text.original)]
        first = prompt_block_text(content[0]) if content else None
        content = [_unframe_user_block(block) for block in content]
        if isinstance(first, FramedUserText) and not first.injected:
            # The user wrote this block, even if it looks like an upload preamble.
            # Later blocks can hold server text by now, so the saved text decides.
            if original_content == message_content_to_text(content):
                original_content = get_original_user_content_text(content)
        else:
            content, original_content = resolve_original_user_content(content, original_content)
        if get_original_user_content_text(content) != original_content:
            content = replace_content_blocks_text(content, original_content)
        restored_content = [{**block, "type": "text"} if isinstance(block, Mapping) and prompt_block_text(block) is not None else block for block in content]
    else:
        restored_content = original_content

    return message.model_copy(
        update={
            # Pydantic deep-copies the original model for ``deep=True``, but
            # applies values supplied through ``update`` without copying them.
            # Keep the persisted/UI copy fully isolated from the model-facing
            # message, including nested image/file blocks and metadata.
            "content": deepcopy(restored_content),
            "additional_kwargs": deepcopy(additional_kwargs),
        },
        deep=True,
    )


def is_failure_notice(message: object) -> bool:
    """An assistant status saved for readers and excluded from model prompts."""
    if isinstance(message, Mapping):
        role, data = message.get("type"), message.get("additional_kwargs")
    else:
        role, data = getattr(message, "type", None), getattr(message, "additional_kwargs", None)
    return role == "ai" and isinstance(data, Mapping) and (data.get("deerflow_error_fallback") is True or data.get("error_type") == "model_failure")


def is_real_user_message(message: object) -> bool:
    """Return whether ``message`` is a real user-authored HumanMessage.

    Middleware-injected hidden HumanMessages and summarization markers should not
    drive user-intent features such as slash-skill activation or MCP routing.
    """
    if not isinstance(message, HumanMessage):
        return False
    if message.name == SUMMARY_MESSAGE_NAME:
        return False
    if message.additional_kwargs.get("hide_from_ui"):
        return False
    return True


def is_delivered_run_input(message: Any) -> bool:
    """Whether a running Run or subtask received this message between two model calls.

    That is a steer, a late subtask result, or an instruction to a running subtask.
    """
    if not isinstance(message, HumanMessage):
        return False
    kwargs = message.additional_kwargs or {}
    return message.name == SUBAGENT_RESULT_MESSAGE_NAME or bool(kwargs.get("run_input_id")) or kwargs.get(SUBTASK_INSTRUCTION_KEY) is True
