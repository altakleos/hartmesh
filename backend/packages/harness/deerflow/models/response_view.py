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


def without_service(kwargs: Any) -> Any:
    """``additional_kwargs`` without the digest of the address a signed call came from.

    Like the provider's and the model's names, it says who answered.
    """
    calls = kwargs.get("tool_calls") if isinstance(kwargs, dict) else None
    if not isinstance(calls, list) or not any(isinstance(call, dict) and "service" in call for call in calls):
        return kwargs
    return {**kwargs, "tool_calls": [{key: item for key, item in call.items() if key != "service"} if isinstance(call, dict) else call for call in calls]}


def with_services_kept(messages: list[Any], stored: list[Any]) -> list[Any]:
    """``messages`` a client writes, over ``stored``: a signed call keeps the digest its view left out.

    Only for the same message id whose calls, names and arguments too, came back as they were shown.
    """
    signed = {}
    for message in stored:
        kwargs = getattr(message, "additional_kwargs", None)
        if getattr(message, "id", None) and without_service(kwargs) is not kwargs:
            signed[message.id] = (message.tool_calls, without_service(kwargs)["tool_calls"], kwargs["tool_calls"])

    def kept(message: Any) -> Any:
        made, shown, calls = signed.get(getattr(message, "id", None), (None, None, None))
        if calls is None or message.tool_calls != made or message.additional_kwargs.get("tool_calls") != shown:
            return message
        return message.model_copy(update={"additional_kwargs": {**message.additional_kwargs, "tool_calls": calls}})

    return [kept(message) for message in messages] if signed else messages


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
    extra = message.get("additional_kwargs") if isinstance(message, dict) else getattr(message, "additional_kwargs", None)
    if (visible := without_service(extra)) is not extra:
        message = {**message, "additional_kwargs": visible} if isinstance(message, dict) else message.model_copy(update={"additional_kwargs": visible})
        value = {**value, "content": message} if is_event else message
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
    from deerflow.agents.memory.lookups import quiet_old_lookups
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
                    if key == "additional_kwargs":
                        data[key] = item = without_service(item)
                    scrub(item, metadata=key == "metadata")

    scrub(payload)
    return quiet_old_lookups(payload)
