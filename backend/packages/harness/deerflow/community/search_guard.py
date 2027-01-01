"""One rule for every configured search: a failure reads the same, and every call ends.

``get_available_tools`` wraps each configured ``web_search``, ``image_search``
and ``web_fetch`` in :func:`guard_search_tool`, whichever company serves it, so
a search added later is held to the same rules without a change to it:

* The call runs under a deadline (``timeout`` in the tool's entry, else 20 s for
  a search and 60 s for a fetch) and is cancelled when it passes. A client that
  is async ends its connection with it; a blocking client cannot be ended from
  outside, so the bundled ones are async.
* A failure -- :class:`SearchUnavailable` raised by a client, any other
  exception, the deadline, or a reply in no shape a search returns -- becomes one
  fixed sentence. Nothing the company wrote, and no exception text, reaches the AI.
* "Nothing found" is a search's own empty reply and passes as it is.
* Each failure writes one log line: the search, the kind, the status or code,
  and the sources with their reasons where a search has them. Never the question
  or the company's text.
"""

from __future__ import annotations

import asyncio
import functools
import importlib
import json
import logging
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from typing import Any, Literal

from langchain_core.tools import BaseTool, ToolException
from langgraph.errors import GraphBubbleUp
from langgraph.types import Command

from deerflow.community.web_reads import observe_web_reads, web_read
from deerflow.config.tool_config import GUARDED_TOOLS, timeout_problem
from deerflow.logging_config import redact_header_values

logger = logging.getLogger(__name__)

__all__ = ["GUARDED_TOOLS", "SearchUnavailable", "call_admitted", "call_answered", "call_remaining", "call_waiting", "guard_search_tool", "inner_wait", "kind_for_status"]

#: Seconds a call may take, its own retries included, unless its entry says otherwise.
DEFAULT_LIMITS = {"web_search": 20.0, "image_search": 20.0, "web_fetch": 60.0}

# Written for the model to act on: answer from what it already knows, and tell
# the person plainly that the web was not checked.
SEARCH_UNAVAILABLE_MESSAGE = "Web search is unavailable right now: the search service did not answer. Do not retry it this turn. Answer from what you already know, and tell the person clearly that you could not check the web for this."
# Worded for a tool whose caller is about to generate an image.
IMAGE_SEARCH_UNAVAILABLE_MESSAGE = "Image search is unavailable right now: the search service did not answer. Do not retry it this turn. Continue without reference images, and tell the person you could not look any up."
FETCH_UNAVAILABLE_MESSAGE = "The page could not be read right now: the reading service did not answer. Do not retry it this turn. Answer from what you already have, and tell the person clearly that you could not read the page."

UNAVAILABLE_MESSAGES = {"web_search": SEARCH_UNAVAILABLE_MESSAGE, "image_search": IMAGE_SEARCH_UNAVAILABLE_MESSAGE, "web_fetch": FETCH_UNAVAILABLE_MESSAGE}

#: ``misconfigured`` is the installation's own fault (a key or entry field); its status names the field.
Kind = Literal["refused", "limit", "server", "unreadable", "busy", "no_answer", "misconfigured"]


class SearchUnavailable(Exception):
    """A search company could not serve this call.

    Carries what the log may say and nothing the company wrote: the kind, an
    HTTP status or the company's own error code, and for a search made of
    several sources, each source with its reason.
    """

    def __init__(self, kind: Kind, status: int | str | None = None, sources: Sequence[tuple[str, str]] = ()) -> None:
        super().__init__(kind)
        self.kind = kind
        self.status = status
        self.sources = tuple(sources)


def kind_for_status(status: int) -> Kind:
    """The kind of failure an HTTP status from a search company means."""
    if status in (401, 403):
        return "refused"
    if status in (402, 429, 432):
        return "limit"
    return "server"


def call_limit(name: str, extra: dict[str, Any] | None) -> float:
    """The seconds one call of ``name`` may take under its entry."""
    value = (extra or {}).get("timeout")
    if value is None:
        return DEFAULT_LIMITS[name]
    if timeout_problem(value) is not None:
        # The configuration was checked when it loaded; a value that slips
        # past (a hand-built config in a test) falls back rather than hang.
        return DEFAULT_LIMITS[name]
    return float(value)


def _label(tool: BaseTool, use: str) -> str:
    module = use.split(":", 1)[0]
    try:
        label = getattr(importlib.import_module(module), "SEARCH_LABEL", None)
    except Exception:
        label = None
    if not label:
        parts = module.split(".")
        label = parts[-2] if len(parts) >= 2 and parts[-1] == "tools" else parts[-1]
    return f"{tool.name} ({label})"


#: The deadline of the guarded call under way in this task, and its limit.
_CALL: ContextVar[tuple[asyncio.Timeout, float] | None] = ContextVar("search_guard_call", default=None)


waiting_for_slot: ContextVar[bool] = ContextVar("search_waiting_for_slot", default=False)


def request_timeout(default: float = 30) -> float:
    """Keep transport timeouts from truncating a longer configured call."""
    current = _CALL.get()
    return max(default, current[1]) if current else default


def _reschedule(when: float | None) -> None:
    """Move the deadline of the call under way, if there is one and it has not already fired.

    The hooks below are for the call's own task: a child task inherits the call
    and would move its parent's deadline, and a thread must not call them.
    """
    current = _CALL.get()
    if current is None:
        return
    try:
        current[0].reschedule(when)
    except RuntimeError:
        # The limit has already fired (a tool caught the cancel and went on):
        # the call is ending as unavailable, and the hook changes nothing.
        pass


def call_waiting() -> None:
    """Say the call is about to wait for one of this process's places: the limit stops.

    The wait is bounded without it, since every call holding a place is itself
    held to its limit (the default fetch's page reduction after
    :func:`call_answered` is bounded by the page's size instead). Pair it with
    :func:`call_admitted`. Outside a guarded call it does nothing.
    """
    _reschedule(None)


def call_admitted() -> None:
    """Say the call has its place: its limit counts from now.

    A tool that lets only so many calls run at once calls :func:`call_waiting`
    before it waits and this once it has its place, so the wait is not taken
    from the time the company or the site gets. Outside a guarded call it does
    nothing.
    """
    current = _CALL.get()
    if current is not None:
        _reschedule(asyncio.get_running_loop().time() + current[1])


def call_answered() -> None:
    """Say the company or the site has answered: what is left is local work.

    A fetch that reduces a page in a worker thread calls this before it does:
    cancellation cannot stop that thread, so the limit would only turn a page
    already read into a failure. Outside a guarded call it does nothing.
    """
    _reschedule(None)


def call_remaining() -> float | None:
    """Seconds left of the guarded call under way, or None outside one or while it is paused.

    A search that would sleep before a retry asks this, so that a wait past the
    end of the call is reported as what it is (a limit reached) at once.
    """
    current = _CALL.get()
    if current is None:
        return None
    when = current[0].when()
    return None if when is None else when - asyncio.get_running_loop().time()


def inner_wait(seconds: float, limit: float, margin: float) -> float:
    """A provider's own wait inside a call held to ``limit``.

    It ends ``margin`` before the limit (never below half of it), so that the
    provider's own answer, such as "this site did not answer in time", comes back
    before the limit replaces it with the unavailable sentence.
    """
    return min(seconds, max(limit - margin, limit / 2))


def _log_failure(label: str, kind: str, status: int | str | None = None, sources: Sequence[tuple[str, str]] = ()) -> None:
    detail = kind if status is None else f"{kind} {status}"
    if sources:
        detail += "; sources: " + ", ".join(f"{name}: {reason}" for name, reason in sources)
    logger.error("%s failed: %s", label, detail)


def _is_search_reply(reply: object) -> bool:
    """A search's reply: results as a JSON list, or an object holding a ``results`` list."""
    if not isinstance(reply, str):
        return False
    try:
        data = json.loads(reply)
    except ValueError:
        return False
    if isinstance(data, list):
        return all(isinstance(row, dict) for row in data)
    return isinstance(data, dict) and isinstance(data.get("results"), list) and "error" not in data


def _is_fetch_reply(reply: object) -> bool:
    """A fetch's reply: the page as text, or a typed outcome the fetch built itself."""
    return isinstance(reply, Command) or (isinstance(reply, str) and bool(reply.strip()))


def _without_header_values(reply: Any) -> Any:
    """A fetch answers a failure as ``Error: ...``, often with its client's own text, which can quote the key it sent."""
    if isinstance(reply, tuple):
        return (_without_header_values(reply[0]), *reply[1:])
    return redact_header_values(reply) if isinstance(reply, str) and reply.startswith("Error: ") else reply


def guard_search_tool(tool: BaseTool, use: str, extra: dict[str, Any] | None, *, on_failure: Callable[[str, int | str | None], None] | None = None) -> BaseTool:
    """Return a copy of ``tool`` held to the rules above. The original is left as it is."""
    from deerflow.tools.sync import make_sync_tool_wrapper

    name = tool.name
    limit = call_limit(name, extra)
    label = _label(tool, use)
    recognised = _is_fetch_reply if name == "web_fetch" else _is_search_reply
    unavailable = UNAVAILABLE_MESSAGES[name]
    inner_async = getattr(tool, "coroutine", None)
    inner_sync = None if inner_async is not None else getattr(tool, "func", None)
    if inner_async is None and inner_sync is None:
        # A ``BaseTool`` subclass with its own ``_run``/``_arun``: nothing to
        # wrap without rebuilding the class, so it is left as it is (none of
        # the bundled tools is one).
        logger.warning("%s is not a function tool; it is not held to the search failure rule", label)
        return tool
    if getattr(tool, "response_format", "content") == "content_and_artifact":
        # Such a tool answers (content, artifact): the content is the reply,
        # and a failure keeps the shape with no artifact.
        recognised_content = recognised

        def recognised(reply: object) -> bool:
            return isinstance(reply, tuple) and len(reply) == 2 and recognised_content(reply[0])

    def failed(kind: str, status: int | str | None = None, sources: Sequence[tuple[str, str]] = ()) -> ToolException:
        _log_failure(label, kind, status, sources)
        if on_failure is not None:
            on_failure(kind, status)
        return ToolException(unavailable)

    # ``wraps`` keeps the inner function's module, name and signature: callers
    # that go by them (which tools a synth may use, which arguments LangChain
    # passes) see the search, not this wrapper.
    @functools.wraps(inner_async or inner_sync)
    async def guarded(*args: Any, **kwargs: Any) -> Any:
        try:
            queued = False
            async with asyncio.timeout(limit) as deadline:
                token = _CALL.set((deadline, limit))
                queue_token = waiting_for_slot.set(False)
                try:
                    with observe_web_reads() as reads:
                        if inner_async is not None:
                            reply = await inner_async(*args, **kwargs)
                        else:
                            # A blocking search added later: the deadline answers the
                            # AI, but its thread runs on until its own client stops.
                            reply = await asyncio.to_thread(inner_sync, *args, **kwargs)
                finally:
                    queued = waiting_for_slot.get()
                    waiting_for_slot.reset(queue_token)
                    _CALL.reset(token)
        except SearchUnavailable as e:
            raise failed(e.kind, e.status, e.sources) from None
        except TimeoutError:
            raise failed("busy" if queued else "no_answer") from None
        except GraphBubbleUp:
            raise
        except Exception as e:
            raise failed("error", type(e).__name__) from None
        if not recognised(reply):
            raise failed("unreadable")
        # A failed attempt hidden by a fallback supplied no material.
        answer = _without_header_values(reply)
        for source in reads:
            web_read(source)
        return answer

    return tool.model_copy(update={"handle_tool_error": unavailable, "coroutine": guarded, "func": make_sync_tool_wrapper(guarded, name, logged_errors=(ToolException,))})
