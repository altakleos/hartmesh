"""Project the model identity at the two boundaries that carry answers."""

from typing import Any


def is_tool_input(data: dict, key: str) -> bool:
    """A tool may accept fields that share names with message metadata."""
    if key == "tool_calls" and data.get("kind") == "ai":
        # Compact subagent steps omit the call type. Only their input
        # records are opaque, never the surrounding event or its metadata.
        calls = data[key]
        return isinstance(calls, list) and all(isinstance(call, dict) and call.keys() in ({"name", "args"}, {"name", "args", "args_truncated"}) for call in calls)
    return key == "args" and data.get("type") in ("tool_call", "tool_call_chunk", "invalid_tool_call")


def _identified_by(metadata: dict, row: str | None, *, journal: bool) -> dict:
    visible = dict(metadata)
    visible.pop("provider" if journal else "model_provider", None)
    for key in ("model",) if journal else ("model_name", "model"):
        if key in visible:
            if row:
                visible[key] = row
            else:
                del visible[key]
    return visible


def person_view_of_message(value: Any) -> Any:
    """Use only the journal's attribution for this answer, including for retired models.

    Plain checkpoint messages lack this evidence. Never infer it from an
    upstream identifier, which can be shared by several configurations.
    """
    is_event = isinstance(value, dict) and value.get("event_type") == "llm.ai.response"
    message = value.get("content") if is_event else value
    event_meta = value.get("metadata") if is_event else None
    row = None
    if isinstance(event_meta, dict):
        if isinstance(event_meta.get("row"), str):
            row = event_meta["row"]
        value = {**value, "metadata": _identified_by(event_meta, row, journal=True)}
    response = message.get("response_metadata") if isinstance(message, dict) else getattr(message, "response_metadata", None)
    if not response or not isinstance(response, dict):
        return value
    update = {"response_metadata": _identified_by(response, row, journal=False)}
    if isinstance(message, dict):
        message = {**message, **update}
    elif hasattr(message, "model_copy"):
        message = message.model_copy(update=update)
    return {**value, "content": message} if is_event else message


# Stream buffers are shared. Permit individual fields here only after
# checking their contents on every supported client.
_STREAM_RESPONSE_FIELDS: frozenset[str] = frozenset()


def serialize_for_stream(chunk: Any, *, mode: str) -> Any:
    """Filter the serializer's fresh containers before either bridge sees them."""
    from deerflow.runtime.serialization import serialize

    payload = serialize(chunk, mode=mode)
    tuple_metadata = payload[1] if mode in {"messages", "messages-tuple"} and isinstance(payload, list) and len(payload) == 2 else None

    def scrub(data, *, metadata=False):
        if isinstance(data, list):
            for part in data:
                scrub(part)
        elif isinstance(data, dict):
            if metadata or data is tuple_metadata:
                for key in list(data):
                    if isinstance(key, str) and key.startswith("ls_"):
                        del data[key]
            for key, item in data.items():
                if key == "response_metadata":
                    data[key] = {k: v for k, v in item.items() if k in _STREAM_RESPONSE_FIELDS} if isinstance(item, dict) else {}
                elif key != "usage_metadata" and not is_tool_input(data, key):
                    scrub(item, metadata=key == "metadata")

    scrub(payload)
    return payload
