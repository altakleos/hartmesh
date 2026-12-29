"""Marks a message as coming from a person, the host or a stranger, and nobody else marks it.

The values are those of :data:`deerflow.utils.messages.SENDER_KINDS`. The run's
context carries one for the run, each human message of its input one of its own.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import Request
from langchain_core.messages import BaseMessage, HumanMessage

from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_INTERNAL, AUTH_SOURCE_PAT, AUTH_SOURCE_SESSION
from app.gateway.internal_auth import get_trusted_internal_owner_user_id
from deerflow.agents.middlewares.message_utils import is_genuine_user_message
from deerflow.utils.messages import SENDER_KIND_HOST, SENDER_KIND_KEY, SENDER_KIND_PERSON, SENDER_KIND_STRANGER, SENDER_KIND_UNKNOWN, SENDER_KINDS


def sender_kind(request: Request, origin: Mapping[str, str] | None, *, work: bool, publication: bool) -> str:
    """Who sends the run this request starts.

    *origin* is the run's admitted ``deerflow_origin``, *work* says that it starts
    an assignment, *publication* that it delivers a message of a linked bot chat.
    A chat app's message is a person's only where its connection names the account
    it acts for.
    """
    kind = origin["kind"] if origin is not None else None
    if kind == "github":
        return SENDER_KIND_STRANGER
    if work or kind not in (None, "im_channel"):
        return SENDER_KIND_HOST
    source = getattr(getattr(request, "state", None), "auth_source", None)
    if source == AUTH_SOURCE_INTERNAL:
        known = publication or (kind == "im_channel" and get_trusted_internal_owner_user_id(request) is not None)
        return SENDER_KIND_PERSON if known else SENDER_KIND_UNKNOWN
    return SENDER_KIND_PERSON if source in (AUTH_SOURCE_SESSION, AUTH_SOURCE_PAT, AUTH_SOURCE_AUTH_DISABLED) else SENDER_KIND_UNKNOWN


def _of_message(message: HumanMessage, kind: str) -> str:
    # A hidden note or a summary that comes with a person's input is not what they said.
    return SENDER_KIND_UNKNOWN if kind == SENDER_KIND_PERSON and not is_genuine_user_message(message) else kind


def stamp_sender_kind(graph_input: dict[str, Any], kind: str) -> dict[str, Any]:
    """Stamp every human message of a run's input, whatever its caller sent under the key."""
    if not isinstance(graph_input.get("messages"), list):
        return graph_input
    messages = []
    for message in graph_input["messages"]:
        if isinstance(message, BaseMessage):
            kwargs = {key: value for key, value in message.additional_kwargs.items() if key != SENDER_KIND_KEY}
            if isinstance(message, HumanMessage):
                kwargs[SENDER_KIND_KEY] = _of_message(message, kind)
            message = message.model_copy(update={"additional_kwargs": kwargs})
        messages.append(message)
    return {**graph_input, "messages": messages}


def keep_sender_kind(graph_input: Any, kind: str) -> None:
    """Give messages that are sent again the sender of their original, in place: the input is stamped already."""
    for message in graph_input.get("messages") or [] if isinstance(graph_input, dict) else []:
        if isinstance(message, HumanMessage):
            message.additional_kwargs[SENDER_KIND_KEY] = _of_message(message, kind)


def stored_sender_kind(additional_kwargs: Mapping[str, Any]) -> str | None:
    """Who sent a stored message, or ``None`` for one that does not say."""
    value = additional_kwargs.get(SENDER_KIND_KEY)
    return value if isinstance(value, str) and value in SENDER_KINDS else None


def keep_stored_sender_kinds(written: Sequence[Any], stored: Sequence[Any]) -> list[Any]:
    """The messages of a state write, each with what the stored state says of it.

    A writer says nothing about a sender. A message that stands as it was keeps what
    it had, a stranger's also with other words; anything else cannot be told.
    """
    before = {message.id: message for message in stored if isinstance(message, HumanMessage) and message.id}
    messages = []
    for message in written:
        if isinstance(message, BaseMessage):
            kwargs = {key: value for key, value in message.additional_kwargs.items() if key != SENDER_KIND_KEY}
            if isinstance(message, HumanMessage):
                original = before.get(message.id)
                kind = stored_sender_kind(original.additional_kwargs) if original is not None else None
                if original is None or (kind != SENDER_KIND_STRANGER and original.content != message.content):
                    kind = SENDER_KIND_UNKNOWN
                if kind is not None:
                    kwargs[SENDER_KIND_KEY] = kind
            message = message.model_copy(update={"additional_kwargs": kwargs})
        messages.append(message)
    return messages
