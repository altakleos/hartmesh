"""What a run looks up in its memory never leaves the Gateway process working on it.

:class:`RunLookups` keeps the question, what was found and the model's thinking from
then on. The saved state, the run's events and the stream get a message that says that
the model looked and nothing else, so nothing has to be removed later and a process
that dies leaves nothing. The run's own requests get the originals back
(:meth:`RunLookups.restore`); later runs are given no trace (:func:`without_lookups`).

A tool is known by running the host's own function, never by its name: an installation can
have a tool of its own that is called the same. Its calls and results are marked with an
empty list, so that nobody takes them for lookups that were saved before there were marks.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from itertools import count
from typing import Any, NamedTuple
from uuid import uuid4

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, ToolMessage

from deerflow.agents.middlewares.dangling_tool_call_middleware import _normalize_tool_arguments as readable_arguments
from deerflow.agents.middlewares.tool_call_args import without_response_chain_id
from deerflow.agents.middlewares.tool_call_metadata import clone_ai_message_with_tool_calls
from deerflow.utils.thinking import _THINKING_BLOCKS as THINKING_BLOCKS
from deerflow.utils.thinking import _THINKING_KWARGS as THINKING_KWARGS
from deerflow.utils.thinking import SHOWN_THINKING_KEY, THINKING_GONE_KEY, both_contents, says_nothing, without_thinking

#: Where whoever starts a run puts its lookups; never a client. Here and not with the other
#: keys, as importing those imports the worker, which imports this.
RUN_LOOKUPS_CONTEXT_KEY = "__deerflow_run_lookups"
#: Server-owned: the ids of the calls of a message that looked something up, and on a result its own.
#: An empty list: a tool of the installation's own has the name of a lookup, and this is none.
LOOKUPS_KEY = "deerflow_lookups"
#: The host's tools that look something up, and the one field each keeps in what is saved.
_FIELDS = {"memory_search": "query", "memory_get": "fact_id"}
_ARGUMENTS = ("args", "arguments", "input")
#: So often a run may search in the usual mode.
MOST_SEARCHES = 8


class _Call(NamedTuple):
    name: str
    #: ``None``: the model wrote something that cannot be read.
    args: dict[str, Any] | None
    said: str


class _Asked(NamedTuple):
    """A lookup's call in one place of an answer, as it was and as it is saved."""

    place: str
    id: str
    original: dict[str, Any]
    quiet: dict[str, Any]


class _Taken(NamedTuple):
    given: AIMessage
    original: AIMessage
    saved: AIMessage
    asked: list[_Asked]


class _Slot:
    """One place of a live answer: the call that is written there now, as far as it can be told."""

    __slots__ = ("begun", "name", "id", "item_id", "arguments", "looked", "held")

    def __init__(self) -> None:
        #: What the pieces of the name can be: a lookup's, or the beginning of one. ``None``: no name yet; none: another tool's.
        self.begun: set[str] | None = None
        self.id = self.item_id = ""
        #: The last piece of a name, whether arguments followed it, and whether a lookup was here.
        self.name, self.arguments, self.looked = "", False, False
        #: Arguments that wait for the whole name.
        self.held = ""


def run_lookups(runtime: Any) -> RunLookups | None:
    """The lookups of the run that *runtime* belongs to; ``None`` where the host keeps none."""
    context = getattr(runtime, "context", None)
    found = context.get(RUN_LOOKUPS_CONTEXT_KEY) if isinstance(context, Mapping) else None
    return found if isinstance(found, RunLookups) else None


def _field(tool: Any) -> str | None:
    """The field that *tool* keeps if it is a lookup of the host's, also a copy with another name or description."""
    from deerflow.agents.memory.tools import look_up_tool, memory_get_tool, memory_search_tool

    runs = getattr(tool, "func", None)
    return next((_FIELDS[own.name] for own in (memory_search_tool, memory_get_tool, look_up_tool) if runs is not None and runs is own.func), None)


def _plain(name: Any) -> str:
    """*name* without what a model gets wrong when it writes one."""
    return name.strip().casefold() if isinstance(name, str) else ""


class RunLookups:
    """One for each run, made by whoever starts it, in the process only.

    ``shown`` is for a person's own chat: its reader goes on seeing the thinking, which is
    kept where no model is sent it. Nobody is shown a bot's.
    """

    def __init__(self, *, shown: bool = True) -> None:
        self._shown = shown
        self._key = secrets.token_bytes(16)
        self._names: dict[str, str] = {}
        self._others: set[str] = set()
        #: Whether all thinking from here on stays in here.
        self.apart = False
        self._thinking_gone = False
        self._taken: dict[str, _Taken] = {}
        self._calls: dict[str, _Call] = {}
        self._asked_by: dict[str, str] = {}
        self._found: dict[str, str] = {}
        self._pieces: dict[Any, dict[Any, _Slot]] = {}
        self._told: set[tuple[Any, str]] = set()
        #: Calls of one answer run at once, each on a thread, and the next number is given to one of them only.
        self._searches = count(1)
        #: Whether the run has made all its searches of the usual mode.
        self.searched_out = False

    def know(self, tools: Iterable[Any]) -> None:
        """Learn from a request which of its tools are the host's lookups."""
        for tool in tools:
            if (name := getattr(tool, "name", None)) is None:
                continue
            if (field := _field(tool)) is not None:
                self._names[_plain(name)] = field
            else:
                self._others.add(name)

    @property
    def offered(self) -> bool:
        """Whether the model can look something up, so that an error can quote its question before there is an answer."""
        return bool(self._names)

    def _is_lookup(self, name: Any) -> bool:
        return _plain(name) in self._names and name not in self._others

    # ── What is saved ────────────────────────────────────────────────────

    def take(self, message: AIMessage) -> AIMessage:
        """Keep a complete answer of the model and return what may be saved of it, the same each time."""
        if LOOKUPS_KEY in message.additional_kwargs:
            return message  # A copy of a saved answer: what stands for the question is no question.
        if not self._names and not self.apart:
            return self._marked_other(message)
        if not message.id:
            message.id = f"lc_run--{uuid4()}"  # Both places that save it are given this object.
        taken = self._taken.get(message.id)
        if taken is not None and THINKING_GONE_KEY in message.additional_kwargs:
            return message  # Such a copy as well; the original keeps its thinking.
        if taken is not None and (message is taken.given or message is taken.saved):
            if message.usage_metadata != taken.saved.usage_metadata:  # Some providers add it late, to the same object.
                taken = taken._replace(saved=taken.saved.model_copy(update={"usage_metadata": message.usage_metadata}))
                self._taken[message.id] = taken
            return taken.saved
        original, calls = self._with_ids(message)
        if not calls and not self.apart:
            return self._marked_other(message)
        self.apart = True
        self._calls |= calls
        asked: list[_Asked] = []
        quiet = _over_calls(original, lambda place: lambda part: self._quiet(part, calls, place, asked))
        # A service that keeps the conversation itself still has the question behind this id.
        saved = without_thinking(without_response_chain_id(quiet), shown=self._shown)
        self._thinking_gone |= THINKING_GONE_KEY in saved.additional_kwargs
        marks: dict[str, Any] = {LOOKUPS_KEY: list(calls)} if calls else {}
        if self._thinking_gone:
            # Every later step, also one that did not think: a service can want what came before its call.
            marks[THINKING_GONE_KEY] = True
        saved = self._marked_other(saved.model_copy(update={"additional_kwargs": {**saved.additional_kwargs, **marks}}))
        self._taken[message.id] = _Taken(message, original, saved, asked)
        return saved

    def _marked_other(self, message: AIMessage) -> AIMessage:
        """*message* with the mark of a tool that only has the name of a lookup, if it calls one and no lookup."""
        if LOOKUPS_KEY in message.additional_kwargs or not any(_plain(call.get("name")) in _FIELDS for call in [*message.tool_calls, *message.invalid_tool_calls]):
            return message
        return message.model_copy(update={"additional_kwargs": {**message.additional_kwargs, LOOKUPS_KEY: []}})

    def _with_ids(self, message: AIMessage) -> tuple[AIMessage, dict[str, _Call]]:
        """*message* with an id of its own for each lookup, and those lookups."""
        assert message.id is not None
        identity = message.id
        # An id that another tool's call has too is not enough to tell the two apart.
        others = [call.get("id") or "" for call in [*message.tool_calls, *message.invalid_tool_calls] if not self._is_lookup(call.get("name"))]
        read = [call.get("id") or "" for call in message.tool_calls if self._is_lookup(call.get("name"))]

        def start(place: str) -> Callable[[Any], Any]:
            # A call that cannot be read stands in a list of its own, after those that can.
            seen = Counter([*others, *read] if place == "invalid" else others)

            def change(part: Any) -> Any:
                if not isinstance(part, dict) or not self._is_lookup(_name(part)):
                    return part
                key = "call_id" if part.get("type") == "function_call" and "call_id" in part else "id"
                if key not in part:
                    return part  # Gemini's own form names no id.
                old = part[key]
                old = old if isinstance(old, str) and old else ""
                new = self._own_id(identity, old, seen[old])
                seen[old] += 1
                return part if new == old else {**part, key: new}

            return change

        original = _over_calls(message, start)
        calls: dict[str, _Call] = {}
        for call in [*original.tool_calls, *original.invalid_tool_calls]:
            if self._is_lookup(call.get("name")):
                args = call.get("args")
                calls[str(call["id"])] = _Call(str(call["name"]), args if isinstance(args, dict) else None, self._said(args))
        return original, calls

    def _own_id(self, message_id: str, old: str, earlier: int) -> str:
        """The call's own id, or a new one if it has none or another call of this run had it."""
        if old and not earlier and self._asked_by.setdefault(old, message_id) == message_id:
            return old
        return f"lookup_{self._sealed(message_id, old, str(earlier))[:16]}"

    def _sealed(self, *parts: str) -> str:
        return hmac.new(self._key, json.dumps(parts).encode(), hashlib.sha256).hexdigest()

    def _said(self, args: Any) -> str:
        """What stands for the question: equal for equal ones in this run, and nothing outside this process can tell which."""
        return self._sealed(args if isinstance(args, str) else json.dumps(args, sort_keys=True, default=str))[:8]

    def _quiet(self, part: Any, calls: Mapping[str, _Call], place: str, asked: list[_Asked]) -> Any:
        if not isinstance(part, dict):
            return part
        identity = next((value for key in ("call_id", "id") if isinstance(value := part.get(key), str) and value in calls), "")
        call = calls.get(identity)
        name = call.name if call is not None else _name(part)
        if not self._is_lookup(name):
            return part
        said = call.said if call is not None else next((one.said for one in calls.values() if one.name == name), "")
        quiet = _with_args(part, {self._names[_plain(name)]: said})
        asked.append(_Asked(place, identity, part, quiet))
        return quiet

    # ── In the run ───────────────────────────────────────────────────────

    def keeps(self, call_id: Any, state: Any) -> bool:
        """Whether this call's question and answer stay in here.

        A run can go on at the tools with a call of one that was stopped: no model was asked
        yet, and only the mark in the saved *state* says that the arguments are no question.
        """
        messages = state.get("messages") if isinstance(state, Mapping) else None
        return self.offered or any(call_id in _ids(message.additional_kwargs.get(LOOKUPS_KEY)) for message in messages or () if isinstance(message, AIMessage))

    def may_search(self) -> bool:
        """Count one more search of this run and say whether it may still be made."""
        number = next(self._searches)
        self.searched_out = self.searched_out or number >= MOST_SEARCHES
        return number <= MOST_SEARCHES

    def still_offered(self, tools: list[Any]) -> list[Any]:
        """*tools* for the next request: without the search once the run has made all of them, or the model goes on asking.

        It stays if it is the only one: some services refuse a request that has calls and no tools.
        """
        others = [tool for tool in tools if _field(tool) is None] if self.searched_out else []
        return others or tools

    def question(self, call_id: Any) -> dict[str, Any] | None:
        """What the model asked by this call; ``None`` if this run did not ask it."""
        call = self._calls.get(call_id) if isinstance(call_id, str) else None
        return None if call is None or call.args is None else dict(call.args)

    def found(self, call_id: str, text: str, *, name: str | None = None) -> ToolMessage:
        """Keep the answer to a call and return the result that may be saved: that there is one."""
        self._found[call_id] = text
        if (call := self._calls.get(call_id)) is not None:
            name = call.name
        return ToolMessage(content="", tool_call_id=call_id, name=name, additional_kwargs={LOOKUPS_KEY: [call_id]})

    def mark_other(self, result: ToolMessage) -> None:
        """Say of *result*, in place, that it is no lookup, whatever its tool says, unless it is one."""
        if result.tool_call_id in self._found:
            return
        kwargs = {key: value for key, value in result.additional_kwargs.items() if key != LOOKUPS_KEY}
        if _plain(result.name) in _FIELDS:
            kwargs[LOOKUPS_KEY] = []
        result.additional_kwargs = kwargs

    def restore(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        """*messages* as this run's model reads them; the same list if nothing was looked up."""
        messages = without_lookups(messages, own=self._taken)
        if not self._taken or not any(message.id in self._taken for message in messages):
            return messages
        given: list[BaseMessage] = []
        for message in messages:
            if isinstance(message, AIMessage) and (taken := self._taken.get(message.id or "")) is not None:
                message = _put_back(message, taken)
            elif isinstance(message, ToolMessage) and message.additional_kwargs.get(LOOKUPS_KEY):
                message = message.model_copy(update={"content": self._found.get(message.tool_call_id, "")})
            given.append(message)
        return given

    # ── Live ─────────────────────────────────────────────────────────────

    def live(self, frame: Any) -> Any:
        """A ``(message, metadata)`` frame of the run's own graph as it may be sent; the same one if it may as it is."""
        if not isinstance(frame, tuple) or len(frame) != 2 or not isinstance(frame[0], AIMessage):
            return frame
        message = self._piece(frame[0]) if isinstance(frame[0], AIMessageChunk) else self.take(frame[0])
        return frame if message is frame[0] else (message, frame[1])

    def for_stream(self, frame: Any) -> Any:
        """Mark ordinary argument fragments that a replay might read without their name."""
        checked = self.live(frame)
        if not isinstance(checked, tuple) or len(checked) != 2 or not isinstance(piece := checked[0], AIMessageChunk) or LOOKUPS_KEY in piece.additional_kwargs:
            return checked

        # The live filter already held back every possible lookup. Only the
        # worker can vouch for what remains when the name came in another frame.
        anonymous = False

        def check(part):
            nonlocal anonymous
            if isinstance(part, dict) and _may_hold_arguments(part) and _possible_lookup_name(_plain(_name(part))) and _with_args(part, None) != part:
                anonymous = True
            return part

        _over_calls(piece, lambda _: check)
        if anonymous:
            return piece.model_copy(update={"additional_kwargs": {**piece.additional_kwargs, LOOKUPS_KEY: []}}), checked[1]
        return checked

    def _piece(self, piece: AIMessageChunk) -> AIMessageChunk:
        if not self._names:
            return self._marked_other(piece) if piece.tool_call_chunks else piece
        slots = self._pieces.setdefault(piece.id, {})
        told: list[str] = []

        def start(place: str) -> Callable[[Any], Any]:
            if place in ("tool_calls", "invalid"):
                return lambda part: part  # What LangChain has read from the pieces is read again below.

            def change(part: Any) -> Any:
                # A provider can announce the next call before sending any arguments.
                if not isinstance(part, dict) or not (_may_hold_arguments(part) or part.get("type") in ("function_call", "tool_call", "tool_use") or part.get("call_id")):
                    return part
                index = part.get("index")
                slot = slots.setdefault((place, index), _Slot())
                if not self._note(slot, part, alone=index is not None):
                    held, slot.held = slot.held, ""
                    return _with_text(part, held) if held else part
                if slot.id and (piece.id, slot.id) not in self._told and self._whole(slot):
                    self._told.add((piece.id, slot.id))
                    told.append(slot.id)
                return _with_args(part, None)

            return change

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
        if update:
            return quiet.model_copy(update=update)
        return self._marked_other(piece) if piece.tool_call_chunks else piece

    def _note(self, slot: _Slot, part: dict[str, Any], *, alone: bool) -> bool:
        """Add a piece to its place, and whether its arguments stay here: they can be a lookup's.

        Pieces without a place or an id of their own can belong to any call before them, so
        after a lookup only a piece that brings another name is let out. ``alone``: the place
        is one call's until an id says that the next one begins.
        """
        identity, item_id = _piece_ids(part)
        # Either id can start a new call before its name arrives. A name that
        # already permits arguments must not carry over to an unfamiliar id.
        ordinary = slot.name and not slot.begun
        if (identity and identity != slot.id and (slot.id or ordinary)) or (item_id and item_id != slot.item_id and (slot.item_id or ordinary)):
            slot.begun, slot.name, slot.arguments, slot.held = None, "", False, ""
            slot.looked = slot.looked and not alone
            slot.id = slot.item_id = ""
        slot.id, slot.item_id = identity or slot.id, item_id or slot.item_id
        name = _name(part)
        if name:
            if slot.name and slot.arguments and name != slot.name:
                slot.begun, slot.id, slot.item_id, slot.held = None, identity, item_id, ""  # A name after arguments is the next call's.
            # Some services send the name in parts, some all of it with every piece, and a new call can begin here.
            joined = {before + name for before in slot.begun or ()}
            slot.begun = {one for one in (name, *joined) if self._can_be_lookup(one)}
            if slot.begun and slot.name and slot.name != name and not any(map(self._can_be_lookup, joined)):
                slot.id, slot.item_id, slot.held = identity, item_id, ""  # Not a further part of the name: another call without an id.
            slot.name, slot.arguments = name, False
        text = _text(part)
        slot.arguments = slot.arguments or bool(text) or _with_args(part, None) != part
        if self._whole(slot):
            slot.looked, slot.held = True, ""
            return True
        if slot.begun and slot.arguments and slot.begun & self._others:
            slot.begun = set()  # The arguments come after the whole name, and a tool is called just that.
        if slot.begun is None or slot.begun:
            slot.held += text
            return True
        return slot.looked and not name and not identity

    def _can_be_lookup(self, begun: str) -> bool:
        plain = _plain(begun)
        return self._is_lookup(begun) if plain in self._names else any(name.startswith(plain) for name in self._names)

    def _whole(self, slot: _Slot) -> bool:
        return any(_plain(name) in self._names for name in slot.begun or ())


# ── The places a call can be in ───────────────────────────────────────────


def _piece_ids(part: Mapping[str, Any]) -> tuple[str, str]:
    """A Responses item id identifies fragments but must never mark a lookup as its call id."""
    raw, call = part.get("id"), part.get("call_id")
    raw = raw if isinstance(raw, str) else ""
    call = call if isinstance(call, str) and call else raw
    if call.startswith("fc_"):
        return "", call
    return call, raw if raw.startswith("fc_") else ""


def _name(part: Mapping[str, Any]) -> str:
    holder = part["function"] if isinstance(part.get("function"), dict) else part
    name = holder.get("name")
    return name if isinstance(name, str) else ""


def _may_hold_arguments(part: Mapping[str, Any]) -> bool:
    return isinstance(part.get("function"), dict) or "partial_json" in part or any(key in part for key in _ARGUMENTS)


def _text(part: Mapping[str, Any]) -> str:
    """The piece of a call's arguments that *part* brings."""
    holder = part["function"] if isinstance(part.get("function"), dict) else part
    return next((text for key in ("partial_json", *_ARGUMENTS) if isinstance(text := holder.get(key), str) and text), "")


def _with_text(part: dict[str, Any], before: str) -> dict[str, Any]:
    """*part* with the arguments that came *before* it in front of its own."""
    if isinstance(part.get("function"), dict):
        return {**part, "function": _with_text(part["function"], before)}
    key = next((key for key in ("partial_json", *_ARGUMENTS) if key in part and not isinstance(part[key], dict)), None)
    return part if key is None else {**part, key: before + (part[key] or "")}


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
        changed = {name: over(kwargs[name], place) for name, place in (("tool_calls", "raw"), ("tool_outputs", "outputs")) if name in kwargs}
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
    """*message* with what was taken out of it: the lookups' arguments, the thinking and the response's id.

    Everything else stays as the run has it by now: other calls are repaired or held back on
    the way to a request, a notice is added.
    """
    original, saved = taken.original, taken.saved
    content = message.content
    if content == saved.content:
        content = original.content
    else:
        kept = [call.get("id") for call in [*message.tool_calls, *message.invalid_tool_calls]]
        gone = [one for call in [*saved.tool_calls, *saved.invalid_tool_calls] if (one := call.get("id")) and one not in kept]
        before, whole = (_without_calls(one, gone).content for one in (saved, original))
        if content == before:
            content = whole
        elif isinstance(content, list) and isinstance(before, list) and isinstance(whole, list) and content[: len(before)] == before:
            content = [*whole, *content[len(before) :]]
    marks = (LOOKUPS_KEY, THINKING_GONE_KEY, SHOWN_THINKING_KEY)
    kwargs = {key: value for key, value in message.additional_kwargs.items() if key not in marks}
    update = {"content": content, "additional_kwargs": _back(kwargs, original.additional_kwargs, saved.additional_kwargs), "response_metadata": _back(message.response_metadata, original.response_metadata, saved.response_metadata)}
    message = message.model_copy(update=update)

    def start(place: str) -> Callable[[Any], Any]:
        here = [one for one in taken.asked if one.place == place]
        before, whole = (one.additional_kwargs.get("tool_calls") if place == "raw" else None for one in (saved, original))
        # Thinking can also be a signature beside another call.
        signed = {part["id"]: (part, old) for part, old in zip(whole or (), before or (), strict=True) if isinstance(part, dict) and part.get("id")}

        def change(part: Any) -> Any:
            if not isinstance(part, dict):
                return part
            for one in here:
                if one.id in (part.get("call_id"), part.get("id")) if one.id else one.quiet == part:
                    return _readable(one.original) if place in ("invalid", "raw") else one.original
            return _back(part, *signed[part["id"]]) if part.get("id") in signed else part

        return change

    return _over_calls(message, start)


def _back(now: Mapping[str, Any], original: Mapping[str, Any], saved: Mapping[str, Any]) -> dict[str, Any]:
    """*now* with what was taken out of *original* for *saved*."""
    return {**now, **{key: value for key, value in original.items() if key not in saved}}


def _readable(part: dict[str, Any]) -> dict[str, Any]:
    """*part* as it can be sent again: services refuse arguments that are no JSON object."""
    if isinstance(part.get("function"), dict):
        return {**part, "function": {**part["function"], "arguments": readable_arguments(part["function"].get("arguments"))}}
    return {**part, "args": readable_arguments(part["args"])} if "args" in part else part


def _without_calls(message: AIMessage, gone: Iterable[Any]) -> AIMessage:
    return _with_calls(message, [one for call in [*message.tool_calls, *message.invalid_tool_calls] if (one := call.get("id")) not in gone])


def _with_calls(message: AIMessage, kept: list[Any]) -> AIMessage:
    message = message.model_copy(update={"invalid_tool_calls": [call for call in message.invalid_tool_calls if call.get("id") in kept]})
    return clone_ai_message_with_tool_calls(message, [call for call in message.tool_calls if call.get("id") in kept])


def without_lookups(messages: list[BaseMessage], *, own: Mapping[str, Any] | None = None) -> list[BaseMessage]:
    """*messages* without the lookups in them and their results; the same list if there are none.

    ``own`` names the messages whose lookups stay. Only what is saved decides, so an old
    conversation reads the same in every later request.
    """
    own = own or {}
    if not any(message.additional_kwargs.get(LOOKUPS_KEY) and message.id not in own for message in messages):
        return messages
    left: list[BaseMessage] = []
    gone: set[Any] = set()
    here = False
    words: AIMessage | None = None  # Said beside a lookup, with no call left.
    for message in messages:
        if isinstance(message, ToolMessage) and (message.tool_call_id in gone or (message.additional_kwargs.get(LOOKUPS_KEY) and not here)):
            continue
        if isinstance(message, AIMessage):
            here = message.id in own
            gone = set() if here else {*_ids(message.additional_kwargs.get(LOOKUPS_KEY))}
            if gone:
                message = _without_calls(message, gone)
            if words is not None:
                if (joined := _joined(words, message)) is not None:
                    left.pop()
                    message = joined
                words = None
            if gone and not message.tool_calls and not message.invalid_tool_calls:
                if says_nothing(message.content):
                    continue
                words = message
        else:
            words = None
        left.append(message)
    return left


def with_lookups_kept(messages: list[Any], stored: list[Any]) -> list[Any]:
    """*messages* a client writes, over *stored*: only the host marks a lookup, so the mark stays with its own calls."""
    marks = {message.id: _marked(message) for message in stored if isinstance(message, AIMessage) and message.id and LOOKUPS_KEY in message.additional_kwargs}
    if not marks:
        return messages

    def kept(message: Any) -> Any:
        if not isinstance(message, AIMessage) or message.id not in marks:
            return message
        mark = [call["id"] for call in [*message.tool_calls, *message.invalid_tool_calls] if (call.get("id"), call.get("name")) in marks[message.id]]
        return message.model_copy(update={"additional_kwargs": {**message.additional_kwargs, LOOKUPS_KEY: mark}})

    return [kept(message) for message in messages]


def _marked(message: AIMessage) -> set[tuple[Any, Any]]:
    """The lookups of a saved answer, by id and name."""
    ids = _ids(message.additional_kwargs[LOOKUPS_KEY])
    return {(call.get("id"), call.get("name")) for call in [*message.tool_calls, *message.invalid_tool_calls] if call.get("id") in ids}


def _ids(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _joined(words: AIMessage, answer: AIMessage) -> AIMessage | None:
    """*answer* with the *words* before it: some chat templates refuse two answers in a row."""
    if isinstance(answer.content, list) and any(isinstance(block, dict) and block.get("type") in THINKING_BLOCKS for block in answer.content):
        return None  # Thinking stands first in its message.
    marks = {THINKING_GONE_KEY: True} if words.additional_kwargs.get(THINKING_GONE_KEY) else {}
    return without_response_chain_id(answer.model_copy(update={"content": both_contents(words.content, answer.content), "additional_kwargs": {**answer.additional_kwargs, **marks}}))


# ── From before lookups were kept apart ───────────────────────────────────


def _possible_lookup_name(name: str) -> bool:
    # A replay can start with a suffix of the name, or with no name at all.
    return any(name in tool for tool in _FIELDS)


class ReplayCalls:
    """Which positions of an older stream this reader knows are another tool's.

    A cursor or eviction can leave only the arguments. Never infer a name from
    their contents, or from a different answer or subgraph.
    """

    def __init__(self) -> None:
        self._ordinary: dict[tuple[str, str, str, int | str], tuple[str, str]] = {}

    def quiet(self, event: str, value: Any) -> Any:
        if event.split("|", 1)[0] not in ("messages", "messages-tuple"):
            return value
        pair = isinstance(value, (list, tuple)) and value
        message = value[0] if pair else value
        if not isinstance(message, dict) or message.get("type") != "AIMessageChunk" or LOOKUPS_KEY in (message.get("additional_kwargs") or {}):
            return value

        def start(place: str):
            def change(part):
                if not isinstance(part, dict):
                    return part
                name = _plain(_name(part))
                index = part.get("index")
                identity, item_id = _piece_ids(part)
                position = index if isinstance(index, int) else identity or item_id
                key = (event, message.get("id"), place, position)
                identifiable = isinstance(position, (int, str)) and position != "" and isinstance(message.get("id"), str)
                if not _possible_lookup_name(name):
                    if identifiable and (identity or item_id):
                        self._ordinary[key] = identity, item_id
                    elif identifiable:
                        self._ordinary.pop(key, None)
                    return part
                if identifiable:
                    known = self._ordinary.get(key)
                    if not name and known and (not identity or identity == known[0]) and (not item_id or item_id == known[1]):
                        return part
                    self._ordinary.pop(key, None)
                return _with_args(part, None) if _may_hold_arguments(part) or "extras" in part else part

            return change

        quiet = _over_calls(message, start)
        return [quiet, *value[1:]] if pair else quiet


def quiet_old_message(message: dict[str, Any]) -> dict[str, Any]:
    """A serialized message as people get it: a lookup saved by an earlier release says only that it was one.

    Nothing saved is rewritten and models are given it as before. Such a call has no mark, so
    its name is all there is to know it by, and an installation's own tool of that name is left
    out with it: whether it was the host's then, neither the message nor a setting says. What
    is saved today has a mark in both cases.
    """
    kwargs = message.get("additional_kwargs")
    if not isinstance(kwargs, dict) or LOOKUPS_KEY in kwargs or "content" not in message:
        return message
    kind = message.get("type")
    if kind in ("tool", "ToolMessageChunk") and _plain(message.get("name")) in _FIELDS:
        return {**message, "content": "", "artifact": None, "additional_kwargs": {**kwargs, LOOKUPS_KEY: _ids([message.get("tool_call_id")])}}
    calls = [*(message.get("tool_calls") or ()), *(message.get("invalid_tool_calls") or ())] if kind in ("ai", "AIMessageChunk") else []
    named = [call for call in calls if isinstance(call, dict) and _plain(call.get("name")) in _FIELDS]
    if not named:
        return message
    ids = _ids([call.get("id") for call in named])
    quiet = _over_calls(message, lambda _place: lambda part: _with_args(part, {}) if isinstance(part, dict) and (_plain(_name(part)) in _FIELDS or part.get("id") in ids) else part)
    return message if quiet is message else {**quiet, "additional_kwargs": {**quiet["additional_kwargs"], LOOKUPS_KEY: ids}}


def quiet_old_lookups(value: Any) -> Any:
    """Serialized messages, or rows and lists holding them, by :func:`quiet_old_message`."""
    if isinstance(value, list):
        new: Any = [quiet_old_lookups(item) for item in value]
        return value if all(one is other for one, other in zip(new, value, strict=True)) else new
    if isinstance(value, (AIMessage, ToolMessage)):  # A checkpoint's metadata holds what a step wrote as it is.
        dumped = value.model_dump()
        return value if (quiet := quiet_old_message(dumped)) is dumped else quiet
    if not isinstance(value, dict):
        return value
    if "content" in value and isinstance(value.get("additional_kwargs"), dict):
        return quiet_old_message(value)
    new = {key: quiet_old_lookups(item) for key, item in value.items()}
    return value if all(new[key] is value[key] for key in value) else new
