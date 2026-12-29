"""When the Gateway accepted each human message of a run, and that nobody else says so.

Hidden messages of the input carry the time too. ``None`` says that a message
arrived here and that its time is not known: it repeats one from before messages
were stamped. A scheduled prompt or a notification is the input of its run and
has a time as well. Without the key are the reminders, notes and results that the
host puts into a conversation beside the input of a run, and a state that a
client writes.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from langchain_core.messages import BaseMessage, HumanMessage

from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL
from app.gateway.internal_auth import ACCEPTED_AT_HEADER_NAME
from deerflow.utils.messages import ACCEPTED_AT_KEY


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _read(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value)
        return moment.astimezone(UTC) if moment.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def accepted_at_headers(taken_in: float) -> dict[str, str]:
    """What a chat app's connection tells the Gateway: when it took the message in, a Unix time."""
    return {ACCEPTED_AT_HEADER_NAME: _iso(datetime.fromtimestamp(taken_in, UTC))}


def acceptance_time(request: Request) -> str | None:
    """The time for the messages of the run this request starts.

    A queued input was accepted when its sender queued it. A chat app can hold a
    message back until the current reply is finished, so its connection says when
    the message arrived; from any other caller that header means nothing.
    """
    state = getattr(request, "state", None)
    if hasattr(state, "queued_accepted_at"):
        queued = _read(state.queued_accepted_at)
        return _iso(queued) if queued is not None else None
    now = datetime.now(UTC)
    if getattr(state, "auth_source", None) == AUTH_SOURCE_INTERNAL:
        taken_in = _read((getattr(request, "headers", None) or {}).get(ACCEPTED_AT_HEADER_NAME))
        if taken_in is not None:
            now = min(now, taken_in)
    return _iso(now)


def stamp_accepted(graph_input: dict[str, Any], accepted_at: str | None) -> dict[str, Any]:
    """Stamp every human message of a run's input, whatever its caller sent under the key."""
    if not isinstance(graph_input.get("messages"), list):
        return graph_input
    messages = []
    for message in graph_input["messages"]:
        if isinstance(message, BaseMessage):
            kwargs = {key: value for key, value in message.additional_kwargs.items() if key != ACCEPTED_AT_KEY}
            if isinstance(message, HumanMessage):
                kwargs[ACCEPTED_AT_KEY] = accepted_at
            message = message.model_copy(update={"additional_kwargs": kwargs})
        messages.append(message)
    return {**graph_input, "messages": messages}


def keep_accepted(graph_input: Any, accepted_at: str | None) -> None:
    """Give messages that are sent again the time of their original, in place: the input is stamped already."""
    for message in graph_input.get("messages") or [] if isinstance(graph_input, dict) else []:
        if isinstance(message, HumanMessage):
            message.additional_kwargs[ACCEPTED_AT_KEY] = accepted_at


def stored_time(additional_kwargs: Mapping[str, Any]) -> str | None:
    """The time a stored message carries, or ``None`` for one without."""
    value = additional_kwargs.get(ACCEPTED_AT_KEY)
    return value if _read(value) is not None else None


def without_accepted_times(run_input: Any) -> Any:
    """A recorded run input as its caller sent it: a retry of a request is accepted at another time."""
    if not isinstance(run_input, dict) or not isinstance(run_input.get("messages"), list):
        return run_input

    def bare(message: Any) -> Any:
        kwargs = message.get("additional_kwargs") if isinstance(message, dict) else None
        if not isinstance(kwargs, dict) or ACCEPTED_AT_KEY not in kwargs:
            return message
        return {**message, "additional_kwargs": {key: value for key, value in kwargs.items() if key != ACCEPTED_AT_KEY}}

    return {**run_input, "messages": [bare(message) for message in run_input["messages"]]}
