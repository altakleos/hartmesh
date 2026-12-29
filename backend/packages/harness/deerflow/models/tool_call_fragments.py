"""Join the fragments of streamed Chat Completions tool calls, one frame at a time."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from deerflow.models.response_errors import StreamRejection


@dataclass(slots=True)
class _Call:
    """What earlier entries said about one call. Its arguments are not kept here."""

    identity: str = ""
    name: str = ""


@dataclass(slots=True)
class _Entry:
    """One call's fragments within one frame."""

    index: int | None
    extra: dict[str, Any] = field(default_factory=dict)
    function_extra: dict[str, Any] = field(default_factory=dict)
    identity: str = ""
    names: list[str] = field(default_factory=list)
    arguments: list[str] = field(default_factory=list)

    def payload(self) -> dict[str, Any]:
        function = {**self.function_extra, "name": "".join(self.names) or None, "arguments": "".join(self.arguments) if self.arguments else None}
        return {**self.extra, "index": self.index, "id": self.identity or None, "function": function}


class ToolCallFragments:
    """Merge entries that share an index, so no frame lists a call twice.

    A provider may split a call's text inside a frame. LangChain merges across
    frames but not within the opening one, hence this step ahead of it. Create
    an instance per stream and pass each frame through it once: a second pass
    would read a new name as said again. Between frames it remembers IDs and
    names, never arguments, so the cost of a frame does not depend on how much
    text came before.
    """

    def __init__(self) -> None:
        self._calls: dict[int | tuple[int, str], _Call] = {}

    def identity(self, index: int) -> str:
        """The ID an earlier frame gave the call at *index*, or an empty string."""
        call = self._calls.get(index)
        return call.identity if call else ""

    def join(self, entries: Any) -> tuple[list[dict[str, Any]], StreamRejection | None]:
        """Return the joined entries and the first fault that rules the reply out."""
        if not isinstance(entries, list):
            return [], StreamRejection.MALFORMED_PAYLOAD
        faults: list[StreamRejection] = []

        def text(source: dict, key: str) -> str | None:
            value = source.get(key)
            if value is None or isinstance(value, str):
                return value
            faults.append(StreamRejection.MALFORMED_PAYLOAD)
            return ""  # Never turn an invalid value into text.

        frame: dict[Any, _Entry] = {}
        for position, raw in enumerate(entries):
            if not isinstance(raw, dict):
                faults.append(StreamRejection.MALFORMED_PAYLOAD)
                continue
            function = raw.get("function")
            if not isinstance(function, dict):
                if function is not None:
                    faults.append(StreamRejection.MALFORMED_PAYLOAD)
                function = {}  # An entry can state just the ID.
            identity, name, arguments = text(raw, "id"), text(function, "name"), text(function, "arguments")
            index = raw.get("index")
            if index is not None and (type(index) is not int or index < 0):
                faults.append(StreamRejection.INDEX_INVALID)
                index = None
            if index is None:
                # Nothing says which call this belongs to, so leave it alone.
                key, call = ("unindexed", position), _Call()
            else:
                key, call = index, self._calls.setdefault(index, _Call())
                if identity and call.identity and identity != call.identity:
                    # Another call took this index. Keep its text out of the first one.
                    faults.append(StreamRejection.CALL_ID_CONFLICT)
                    key = (index, identity)
                    call = self._calls.setdefault(key, _Call(identity))
            entry = frame.setdefault(key, _Entry(index))
            entry.extra.update((k, v) for k, v in raw.items() if v is not None)
            entry.function_extra.update((k, v) for k, v in function.items() if v is not None)
            entry.identity = entry.identity or identity or ""
            # The known ID together with the whole name so far says them again.
            # Any other name is the next fragment.
            if name and not (identity and identity == call.identity and name == call.name):
                call.name += name
                entry.names.append(name)
            call.identity = call.identity or identity or ""
            if arguments is not None:
                entry.arguments.append(arguments)
        return [entry.payload() for entry in frame.values()], faults[0] if faults else None
