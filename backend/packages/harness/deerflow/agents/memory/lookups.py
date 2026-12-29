"""What a run looks up in its memory never leaves the Gateway process working on it.

:class:`RunLookups` keeps the question, what was found and the model's thinking from
then on. The saved state, the run's events and the stream get a message that says that
the model looked and nothing else, so nothing has to be removed later and a process
that dies leaves nothing. The run's own requests get the originals back
(:meth:`RunLookups.restore`); later runs are given no trace (:func:`without_lookups`).

A tool is known by being the host's own object, never by its name: an installation can
have a tool of its own that is called the same.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from typing import Any, NamedTuple
from uuid import uuid4

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, ToolMessage

from deerflow.agents.middlewares.tool_call_args import without_response_chain_id
from deerflow.agents.middlewares.tool_call_metadata import clone_ai_message_with_tool_calls
from deerflow.utils.thinking import _THINKING_BLOCKS as THINKING_BLOCKS
from deerflow.utils.thinking import _THINKING_KWARGS as THINKING_KWARGS
from deerflow.utils.thinking import SHOWN_THINKING_KEY, THINKING_GONE_KEY, without_thinking

#: Where whoever starts a run puts its lookups; never a client. Here and not with the other
#: keys, as importing those imports the worker, which imports this.
RUN_LOOKUPS_CONTEXT_KEY = "__deerflow_run_lookups"
#: Server-owned: the ids of the calls of a message that looked something up, and on a result its own.
LOOKUPS_KEY = "deerflow_lookups"
#: The host's tools that look something up, and the one field each keeps in what is saved.
_FIELDS = {"memory_search": "query", "memory_get": "fact_id"}
_ARGUMENTS = ("args", "arguments", "input")


class _Call(NamedTuple):
    name: str
    #: ``None``: the model wrote something that cannot be read.
    args: dict[str, Any] | None
    said: str


class _Taken(NamedTuple):
    given: AIMessage
    original: AIMessage
    saved: AIMessage


class _Slot:
    """One call of a live answer, whose name and id come before its arguments."""

    __slots__ = ("name", "id", "told")

    def __init__(self) -> None:
        self.name, self.id, self.told = "", "", False


def run_lookups(runtime: Any) -> RunLookups | None:
    """The lookups of the run that *runtime* belongs to; ``None`` where the host keeps none."""
    context = getattr(runtime, "context", None)
    found = context.get(RUN_LOOKUPS_CONTEXT_KEY) if isinstance(context, Mapping) else None
    return found if isinstance(found, RunLookups) else None


def _own_tools(tools: Iterable[Any]) -> dict[str, str]:
    from deerflow.agents.memory.tools import memory_get_tool, memory_search_tool

    return {tool.name: _FIELDS[tool.name] for tool in tools if tool is memory_search_tool or tool is memory_get_tool}


class RunLookups:
    """One for each run, made by whoever starts it, in the process only.

    ``shown`` is for a person's own chat: its reader goes on seeing the thinking, which is
    kept where no model is sent it. Nobody is shown a bot's.
    """

    def __init__(self, *, shown: bool = True) -> None:
        self._shown = shown
        self._key = secrets.token_bytes(16)
        self._names: dict[str, str] = {}
        #: Whether all thinking from here on stays in here.
        self.apart = False
        self._thinking_gone = False
        self._taken: dict[str, _Taken] = {}
        self._calls: dict[str, _Call] = {}
        self._asked_by: dict[str, str] = {}
        self._found: dict[str, str] = {}
        self._pieces: dict[Any, dict[Any, _Slot]] = {}

    def know(self, tools: Iterable[Any]) -> None:
        """Learn from a request which of its tools are the host's lookups."""
        self._names |= _own_tools(tools)

    # ── What is saved ────────────────────────────────────────────────────

    def take(self, message: AIMessage) -> AIMessage:
        """Keep a complete answer of the model and return what may be saved of it, the same each time."""
        if not self._names or LOOKUPS_KEY in message.additional_kwargs:
            return message
        if not message.id:
            message.id = f"lc_run--{uuid4()}"  # Both places that save it are given this object.
        taken = self._taken.get(message.id)
        if taken is not None and (message is taken.given or message is taken.saved):
            if message.usage_metadata != taken.saved.usage_metadata:  # Some providers add it late, to the same object.
                taken = taken._replace(saved=taken.saved.model_copy(update={"usage_metadata": message.usage_metadata}))
                self._taken[message.id] = taken
            return taken.saved
        original, calls = self._with_ids(message)
        if not calls and not self.apart:
            return message
        self.apart = True
        self._calls |= calls
        quiet = _over_calls(original, lambda _place: lambda part: self._quiet(part, calls))
        # A service that keeps the conversation itself still has the question behind this id.
        saved = without_thinking(without_response_chain_id(quiet), shown=self._shown)
        self._thinking_gone |= THINKING_GONE_KEY in saved.additional_kwargs
        marks: dict[str, Any] = {LOOKUPS_KEY: list(calls)} if calls else {}
        if self._thinking_gone:
            # Every later step, also one that did not think: a service can want what came before its call.
            marks[THINKING_GONE_KEY] = True
        saved = saved.model_copy(update={"additional_kwargs": {**saved.additional_kwargs, **marks}})
        self._taken[message.id] = _Taken(message, original, saved)
        return saved

    def _with_ids(self, message: AIMessage) -> tuple[AIMessage, dict[str, _Call]]:
        """*message* with an id of its own for each lookup, and those lookups."""
        assert message.id is not None
        identity = message.id

        def start(place: str) -> Callable[[Any], Any]:
            seen: Counter[Any] = Counter()

            def change(part: Any) -> Any:
                if not isinstance(part, dict) or _name(part) not in self._names:
                    return part
                key = "call_id" if part.get("type") == "function_call" and "call_id" in part else "id"
                if key not in part:
                    return part  # Gemini's own form names no id.
                old = part[key]
                old = old if isinstance(old, str) and old else ""
                new = self._own_id(identity, old, seen[old], place if place == "invalid" else "")
                seen[old] += 1
                return part if new == old else {**part, key: new}

            return change

        original = _over_calls(message, start)
        calls: dict[str, _Call] = {}
        for call in [*original.tool_calls, *original.invalid_tool_calls]:
            if call.get("name") in self._names:
                args = call.get("args")
                calls[str(call["id"])] = _Call(str(call["name"]), args if isinstance(args, dict) else None, self._said(args))
        return original, calls

    def _own_id(self, message_id: str, old: str, earlier: int, place: str) -> str:
        """The call's own id, or a new one if it has none or another call of this run had it."""
        if old and not earlier and self._asked_by.setdefault(old, message_id) == message_id:
            return old
        return f"lookup_{self._sealed(message_id, old, str(earlier), place)[:16]}"

    def _sealed(self, *parts: str) -> str:
        return hmac.new(self._key, json.dumps(parts).encode(), hashlib.sha256).hexdigest()

    def _said(self, args: Any) -> str:
        """What stands for the question: equal for equal ones in this run, and nothing outside this process can tell which."""
        return self._sealed(args if isinstance(args, str) else json.dumps(args, sort_keys=True, default=str))[:8]

    def _quiet(self, part: Any, calls: Mapping[str, _Call]) -> Any:
        if not isinstance(part, dict):
            return part
        call = next((calls[value] for key in ("call_id", "id") if isinstance(value := part.get(key), str) and value in calls), None)
        name = call.name if call is not None else _name(part)
        if name not in self._names:
            return part
        said = call.said if call is not None else next((one.said for one in calls.values() if one.name == name), "")
        return _with_args(part, {self._names[name]: said})

    # ── In the run ───────────────────────────────────────────────────────

    def question(self, call_id: Any) -> dict[str, Any] | None:
        """What the model asked by this call; ``None`` if this run did not ask it."""
        call = self._calls.get(call_id) if isinstance(call_id, str) else None
        return None if call is None or call.args is None else dict(call.args)

    def found(self, call_id: str, text: str, *, name: str | None = None) -> ToolMessage:
        """Keep the answer to a call and return the result that may be saved: that there is one."""
        self._found[call_id] = text
        return ToolMessage(content="", tool_call_id=call_id, name=name, additional_kwargs={LOOKUPS_KEY: [call_id]})

    def restore(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        """*messages* as this run's model reads them; the same list if nothing was looked up."""
        messages = without_lookups(messages, own=self._taken)
        if not self._taken or not any(message.id in self._taken for message in messages):
            return messages
        given: list[BaseMessage] = []
        for message in messages:
            if isinstance(message, AIMessage) and (taken := self._taken.get(message.id or "")) is not None:
                message = _put_back(message, taken)
            elif isinstance(message, ToolMessage) and LOOKUPS_KEY in message.additional_kwargs:
                message = message.model_copy(update={"content": self._found.get(message.tool_call_id, "")})
            given.append(message)
        return given

    # ── Live ─────────────────────────────────────────────────────────────

    def live(self, frame: Any) -> Any:
        """A ``(message, metadata)`` frame of the run's own graph as it may be sent; the same one if it may as it is."""
        if not self._names or not isinstance(frame, tuple) or len(frame) != 2 or not isinstance(frame[0], AIMessage):
            return frame
        message = self._piece(frame[0]) if isinstance(frame[0], AIMessageChunk) else self.take(frame[0])
        return frame if message is frame[0] else (message, frame[1])

    def _piece(self, piece: AIMessageChunk) -> AIMessageChunk:
        slots = self._pieces.setdefault(piece.id, {})
        told: list[str] = []

        def change(part: Any) -> Any:
            if not isinstance(part, dict) or not _may_hold_arguments(part):
                return part
            slot = slots.setdefault(part.get("index"), _Slot())
            self._note(slot, part)
            # A name that is not whole yet, or not there, can still become a lookup's.
            if slot.name not in self._names and not any(name.startswith(slot.name) for name in self._names):
                return part
            if slot.name in self._names and slot.id and not slot.told:
                slot.told = True
                told.append(slot.id)
            return _with_args(part, None)

        def start(place: str) -> Callable[[Any], Any]:
            # What LangChain has read from the pieces is read again below.
            return (lambda part: part) if place in ("tool_calls", "invalid") else change

        quiet = _over_calls(piece, start)
        update: dict[str, Any] = {}
        if quiet is not piece:
            read = AIMessageChunk(content="", tool_call_chunks=quiet.tool_call_chunks)
            update = {"tool_calls": read.tool_calls, "invalid_tool_calls": read.invalid_tool_calls}
        kwargs = {**quiet.additional_kwargs, **({LOOKUPS_KEY: told} if told else {})}
        content = quiet.content
        if not self._shown:
            kwargs = {key: value for key, value in kwargs.items() if key not in THINKING_KWARGS}
            if isinstance(content, list):
                content = [block for block in content if not (isinstance(block, dict) and block.get("type") in THINKING_BLOCKS)]
        if kwargs != quiet.additional_kwargs or content != quiet.content:
            update |= {"additional_kwargs": kwargs, "content": content}
        return quiet.model_copy(update=update) if update else piece

    @staticmethod
    def _note(slot: _Slot, part: dict[str, Any]) -> None:
        identity = part.get("call_id") or part.get("id")
        if isinstance(identity, str) and identity and not identity.startswith("fc_"):
            if slot.id and slot.id != identity:
                slot.name, slot.told = "", False
            slot.id = identity
        name = _name(part)
        # Some services repeat the whole name with every piece, some send it in parts.
        if name and slot.name != name and slot.name not in _FIELDS:
            slot.name += name


# ── The places a call can be in ───────────────────────────────────────────


def _name(part: Mapping[str, Any]) -> str:
    holder = part["function"] if isinstance(part.get("function"), dict) else part
    name = holder.get("name")
    return name if isinstance(name, str) else ""


def _may_hold_arguments(part: Mapping[str, Any]) -> bool:
    return isinstance(part.get("function"), dict) or "partial_json" in part or any(key in part for key in _ARGUMENTS)


def _over_calls(message: Any, start: Callable[[str], Callable[[Any], Any]]) -> Any:
    """*message*, or its serialized form, with a change made to everything in it that can hold a call.

    ``start`` is told the place and gives the change for it.
    """
    fields = message if isinstance(message, dict) else {name: getattr(message, name, None) for name in ("content", "additional_kwargs", "tool_calls", "invalid_tool_calls", "tool_call_chunks")}
    update: dict[str, Any] = {}

    def over(value: Any, place: str) -> Any:
        if not isinstance(value, list):
            return value
        change = start(place)
        new = [_unwrapped(part, change) for part in value]
        return value if all(one is other for one, other in zip(new, value, strict=True)) else new

    for name, place in (("content", "content"), ("tool_calls", "tool_calls"), ("invalid_tool_calls", "invalid"), ("tool_call_chunks", "chunks")):
        if (new := over(value := fields.get(name), place)) is not value:
            update[name] = new
    kwargs = fields.get("additional_kwargs")
    if isinstance(kwargs, dict):
        changed = {name: over(kwargs[name], "raw") for name in ("tool_calls", "tool_outputs") if name in kwargs}
        if isinstance(kwargs.get("function_call"), dict):
            changed["function_call"] = start("function_call")(kwargs["function_call"])
        if any(new is not kwargs[name] for name, new in changed.items()):
            update["additional_kwargs"] = {**kwargs, **changed}
    if not update:
        return message
    return {**message, **update} if isinstance(message, dict) else message.model_copy(update=update)


def _unwrapped(part: Any, change: Callable[[Any], Any]) -> Any:
    if isinstance(part, dict) and part.get("type") == "non_standard" and isinstance(part.get("value"), dict):
        value = change(part["value"])
        return part if value is part["value"] else {**part, "value": value}
    return change(part)


def _with_args(part: dict[str, Any], args: dict[str, Any] | None) -> dict[str, Any]:
    """*part* with *args* in place of its arguments, whatever their form; ``None``: with none."""
    text = json.dumps(args) if args is not None else ""
    new = dict(part)
    if "partial_json" in new:
        if args is None:
            new["partial_json"] = ""
        else:
            del new["partial_json"]
    for key in _ARGUMENTS:
        if new.get(key) is not None:
            new[key] = dict(args or {}) if isinstance(new[key], dict) else text
    if isinstance(new.get("function"), dict):
        new["function"] = _with_args(new["function"], args)
    if isinstance(new.get("extras"), dict) and "arguments" in new["extras"]:
        new["extras"] = {**new["extras"], "arguments": text}
    if new.get("error"):
        new["error"] = None  # The parser quotes what it could not read.
    return new


# ── What a model is given ─────────────────────────────────────────────────


def _put_back(message: AIMessage, taken: _Taken) -> AIMessage:
    """The original of a saved answer, with what the run has changed of it since: calls held back, a notice added."""
    original, saved = taken.original, taken.saved
    kept = [call.get("id") for call in [*message.tool_calls, *message.invalid_tool_calls]]
    if kept != [call.get("id") for call in [*saved.tool_calls, *saved.invalid_tool_calls]]:
        original, saved = (_with_calls(one, kept) for one in (original, saved))
    content = original.content
    if message.content != saved.content:
        before = saved.content
        if isinstance(message.content, list) and isinstance(before, list) and isinstance(content, list) and message.content[: len(before)] == before:
            content = [*content, *message.content[len(before) :]]
        else:
            content = message.content
    marks = (LOOKUPS_KEY, THINKING_GONE_KEY, SHOWN_THINKING_KEY, "tool_calls", "function_call", "tool_outputs")
    kwargs = {key: value for key, value in message.additional_kwargs.items() if key not in marks}
    return original.model_copy(update={"content": content, "additional_kwargs": {**kwargs, **original.additional_kwargs}})


def _with_calls(message: AIMessage, kept: list[Any]) -> AIMessage:
    message = message.model_copy(update={"invalid_tool_calls": [call for call in message.invalid_tool_calls if call.get("id") in kept]})
    return clone_ai_message_with_tool_calls(message, [call for call in message.tool_calls if call.get("id") in kept])


def without_lookups(messages: list[BaseMessage], *, own: Mapping[str, Any] | None = None) -> list[BaseMessage]:
    """*messages* without the lookups in them and their results; the same list if there are none.

    ``own`` names the messages whose lookups stay. Only what is saved decides, so an old
    conversation reads the same in every later request.
    """
    own = own or {}
    if not any(LOOKUPS_KEY in message.additional_kwargs and message.id not in own for message in messages):
        return messages
    left: list[BaseMessage] = []
    gone: set[Any] = set()
    here = False
    words: AIMessage | None = None  # Said beside a lookup, with no call left.
    for message in messages:
        if isinstance(message, ToolMessage) and (message.tool_call_id in gone or (LOOKUPS_KEY in message.additional_kwargs and not here)):
            continue
        if isinstance(message, AIMessage):
            here = message.id in own
            gone = set() if here else {*_ids(message.additional_kwargs.get(LOOKUPS_KEY))}
            if gone:
                message = _with_calls(message, [call.get("id") for call in [*message.tool_calls, *message.invalid_tool_calls] if call.get("id") not in gone])
            if words is not None:
                if (joined := _joined(words, message)) is not None:
                    left.pop()
                    message = joined
                words = None
            if gone and not message.tool_calls and not message.invalid_tool_calls:
                if _says_nothing(message.content):
                    continue
                words = message
        else:
            words = None
        left.append(message)
    return left


def with_lookups_kept(messages: list[Any], stored: list[Any]) -> list[Any]:
    """*messages* a client writes, over *stored*: only the host marks a lookup, so the mark stays with its answer."""
    marks = {message.id: message.additional_kwargs[LOOKUPS_KEY] for message in stored if isinstance(message, AIMessage) and message.id and LOOKUPS_KEY in message.additional_kwargs}
    if not marks:
        return messages
    return [message.model_copy(update={"additional_kwargs": {**message.additional_kwargs, LOOKUPS_KEY: marks[message.id]}}) if isinstance(message, AIMessage) and message.id in marks else message for message in messages]


def _ids(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _says_nothing(content: Any) -> bool:
    blocks = content if isinstance(content, list) else [content]
    return not any(block.strip() if isinstance(block, str) else block.get("type") != "text" or str(block.get("text") or "").strip() for block in blocks)


def _joined(words: AIMessage, answer: AIMessage) -> AIMessage | None:
    """*answer* with the *words* before it: some chat templates refuse two answers in a row."""
    if isinstance(words.content, str) and isinstance(answer.content, str):
        content: Any = "\n\n".join(text for text in (words.content, answer.content) if text)
    else:
        parts = [content if isinstance(content, list) else [{"type": "text", "text": content}] if content else [] for content in (words.content, answer.content)]
        if any(isinstance(block, dict) and block.get("type") in THINKING_BLOCKS for block in parts[1]):
            return None  # Thinking stands first in its message.
        content = [*parts[0], *parts[1]]
    marks = {THINKING_GONE_KEY: True} if words.additional_kwargs.get(THINKING_GONE_KEY) else {}
    return without_response_chain_id(answer.model_copy(update={"content": content, "additional_kwargs": {**answer.additional_kwargs, **marks}}))


# ── From before lookups were kept apart ───────────────────────────────────


def _old_names() -> frozenset[str]:
    """The names lookups had, without those an installation gives a tool of its own."""
    from deerflow.config.app_config import get_app_config

    try:
        configured = {tool.name for tool in get_app_config().tools}
    except Exception:
        configured = set()
    return frozenset(_FIELDS.keys() - configured)


def quiet_old_message(message: dict[str, Any], names: frozenset[str] | None = None) -> dict[str, Any]:
    """A serialized message as people get it: a lookup saved by an earlier release says only that it was one.

    Nothing saved is rewritten and models are given it as before. Such a call has no mark, so
    its name is all there is to know it by.
    """
    kwargs = message.get("additional_kwargs")
    if not isinstance(kwargs, dict) or LOOKUPS_KEY in kwargs or "content" not in message:
        return message
    kind = message.get("type")
    if kind == "tool" and message.get("name") in _FIELDS:
        if message["name"] not in (_old_names() if names is None else names):
            return message
        return {**message, "content": "", "artifact": None, "additional_kwargs": {**kwargs, LOOKUPS_KEY: _ids([message.get("tool_call_id")])}}
    calls = [*(message.get("tool_calls") or ()), *(message.get("invalid_tool_calls") or ())] if kind in ("ai", "AIMessageChunk") else []
    if not any(isinstance(call, dict) and call.get("name") in _FIELDS for call in calls):
        return message
    names = _old_names() if names is None else names
    ids = _ids([call.get("id") for call in calls if isinstance(call, dict) and call.get("name") in names])
    quiet = _over_calls(message, lambda _place: lambda part: _with_args(part, {}) if isinstance(part, dict) and (_name(part) in names or part.get("id") in ids) else part)
    return message if quiet is message else {**quiet, "additional_kwargs": {**quiet["additional_kwargs"], LOOKUPS_KEY: ids}}


def quiet_old_lookups(value: Any) -> Any:
    """Serialized messages, or rows and lists holding them, by :func:`quiet_old_message`."""
    if isinstance(value, list):
        new: Any = [quiet_old_lookups(item) for item in value]
        return value if all(one is other for one, other in zip(new, value, strict=True)) else new
    if not isinstance(value, dict):
        return value
    if "content" in value and isinstance(value.get("additional_kwargs"), dict):
        return quiet_old_message(value)
    new = {key: quiet_old_lookups(item) for key, item in value.items()}
    return value if all(new[key] is value[key] for key in value) else new
