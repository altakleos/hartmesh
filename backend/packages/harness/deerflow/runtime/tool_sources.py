"""Bind private source observations to the actual messages delivered by a tool."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING
from uuid import uuid4

from langchain_core.messages import ToolMessage
from langgraph.types import Command

from deerflow.community.web_reads import observe_web_reads
from deerflow.runtime import instruction_history

if TYPE_CHECKING:
    from deerflow.mcp.call_checkpoint import CallObservation

logger = logging.getLogger(__name__)
type Sink = Callable[[ToolMessage, tuple[CallObservation, ...]], None]
_sink: ContextVar[Sink | None] = ContextVar("tool_sources", default=None)
_saving = ContextVar("saving_result", default=None)
_published = ContextVar("published_result", default=None)


@contextmanager
def output_receipt():
    """Pair one successful host publication with its durable message, if any."""
    published = {}
    token = _published.set(published)
    try:
        yield published
    finally:
        _published.reset(token)


@contextmanager
def save_output(path, content):
    pending = _saving.get()
    if pending is None:
        yield
        return
    from contextlib import nullcontext

    from deerflow.runtime.result_history import Contribution, History, active_history, contribution
    from deerflow.sandbox.file_material import locate, writing

    scope = nullcontext()
    value = None
    try:
        runtime, observations = pending
        history = active_history()
        if history is not None:
            record = History(history.run)
            record.receive(ToolMessage(id="saved", content="", tool_call_id="saved"), observations())
            current = contribution()
            instruction_history.saved(record.instructions, content)
            value = Contribution(current.reads | frozenset(record.reads), current.unknown or record.unknown, frozenset(record.instructions.items), record.instructions.unknown)
            scope = writing(locate(runtime, path), content, origin=value)
    except Exception:
        pass
    with scope:
        yield
    try:
        published = _published.get()
        if value is not None and published is not None:
            import hashlib

            published[path, hashlib.sha256(content.encode()).hexdigest()] = value
    except Exception:
        pass


@contextmanager
def collect_sources(sink: Sink) -> Iterator[None]:
    """Install a synchronous callback in this run. Empty tuples are known local or trusted deliveries."""
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)


def _messages(result):
    if isinstance(result, ToolMessage):
        return (result,)
    if isinstance(result, Command) and isinstance(result.update, Mapping):
        messages = result.update.get("messages")
        if isinstance(messages, ToolMessage):
            return (messages,)
        if isinstance(messages, (list, tuple)):
            return tuple(m for m in messages if isinstance(m, ToolMessage))
    return ()


@contextmanager
def delivery(request):
    """One buffer per invocation, outside sanitization, budgeting and local refusal paths."""
    sink = _sink.get()
    if sink is None:
        yield lambda result: result
        return
    from deerflow.mcp.call_checkpoint import CallObservation, observe_calls

    events = {}

    def capture(event):
        if event.outside:
            events[event.dispatch_id] = event

    web = []

    def observations(success=True):
        if success:
            web.extend(CallObservation(uuid4().hex, "web", name, True) for name in reads[len(web) :])
        return [*events.values(), *(web if success else [])]

    def finish(result):
        for message in _messages(result):
            try:
                if message.tool_call_id != str(request.tool_call.get("id") or ""):
                    continue
                if not message.id:
                    message.id = str(uuid4())
                sink(message, tuple(observations(message.status == "success")))
                from deerflow.runtime.result_history import _message

                instruction_history.delivered(_message(message), message)
            except (Exception, asyncio.CancelledError):
                logger.warning("Could not associate a tool result with its sources")
        return result

    with observe_calls(capture), observe_web_reads() as reads, instruction_history.delivery():
        token = _saving.set((getattr(request, "runtime", None), observations))
        try:
            yield finish
        finally:
            _saving.reset(token)


@contextmanager
def replay_answer(*, keep_block: bool):
    """Local replacements discard observations. A first block retains the service guidance."""
    if _sink.get() is None:
        yield
        return
    from deerflow.mcp.call_checkpoint import _emit, observe_calls
    from deerflow.mcp.service_answers import ServiceBlocked

    events = []
    try:
        with observe_calls(events.append):
            yield
    except ServiceBlocked:
        if keep_block:
            for event in events:
                _emit(event)
        raise
    for event in events:
        _emit(event)


@contextmanager
def helper_sources() -> Iterator[Callable[[], None]]:
    """The executor copies the active context when scheduling a helper.

    Its private callback can retain observations until report delivery without
    attaching them to the serialized result, runtime configuration or trace.
    """
    if _sink.get() is None:
        yield lambda: None
        return
    from deerflow.mcp.call_checkpoint import _emit, observe_calls
    from deerflow.runtime.result_history import Contribution, helper_history, inherit

    lock = threading.Lock()
    items = {}

    def remember(message, events):
        with lock:
            items.update((event.dispatch_id, event) for event in events)

    def forward():
        forward_instructions()
        if child is not None:
            with child.lock:
                material = Contribution(frozenset(child.reads), child.unknown or child.incomplete)
            if material.reads or material.unknown:
                inherit(material)
            return
        with lock:
            events = tuple(items.values())
        for event in events:
            _emit(event)

    with helper_history() as child, collect_sources(child.receive if child else remember), observe_calls(lambda event: None), observe_web_reads(), instruction_history.helper(child.instructions if child else None) as forward_instructions:
        yield forward
