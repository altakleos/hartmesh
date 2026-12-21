"""Route one agent tool call through independently configured search adapters."""

import asyncio
import functools
import inspect
import json
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.tools import BaseTool, ToolException
from langgraph.errors import GraphBubbleUp
from pydantic import SecretStr

from deerflow.community.provider_credentials import resolve_api_key
from deerflow.community.search_guard import UNAVAILABLE_MESSAGES, guard_search_tool
from deerflow.community.search_signs import Classify, ResponseCheck, Sign, current_check
from deerflow.config.app_config import AppConfig, peek_loaded_app_config, pop_current_app_config, push_current_app_config
from deerflow.config.tool_config import ToolConfig
from deerflow.reflection import resolve_variable
from deerflow.tools.sync import make_sync_tool_wrapper


@dataclass(frozen=True)
class SearchResult:
    """Safe information for a health decision. Never retain the question or reply."""

    kind: str
    status: int | str | None = None
    sign: Sign | None = None


type Observe = Callable[[bool, SearchResult], Awaitable[None]]
type Selection = tuple[ToolConfig | None, Observe | None, Classify | None]
type Resolve = Callable[[], Awaitable[Selection]]
type SearchResolver = Callable[[str], Awaitable[Selection]]


@dataclass(frozen=True)
class _Registration:
    resolve: SearchResolver


_registration: _Registration | None = None
_lock = threading.Lock()


def install_search_resolver(resolve: SearchResolver) -> Callable[[], None]:
    """Install a process-wide lookup at startup. Its cleanup only removes this registration."""
    global _registration
    registration = _Registration(resolve)
    with _lock:
        _registration = registration

    def remove() -> None:
        global _registration
        with _lock:
            if _registration is registration:
                _registration = None

    return remove


async def _resolve(name: str) -> Selection:
    registration = _registration
    if registration is None:
        return None, None, None
    return await registration.resolve(name)


def registered_search_tool(config: AppConfig, name: str) -> BaseTool | None:
    """Leave legacy tool assembly alone unless both a resolver and fallback exist."""
    if _registration is None:
        return None
    builtin = config.get_builtin_search_tool(name)
    if builtin is None:
        return None
    return routed_search_tool(builtin, resolve=functools.partial(_resolve, name))


def _annotate(reply: str) -> str:
    data = json.loads(reply)
    if isinstance(data, list):
        data = {"results": data}
    note = "These results are not restricted to the requested period."
    data["note"] = f"{data['note']} {note}" if data.get("note") else note
    return json.dumps(data, ensure_ascii=False)


async def _attempt(config: ToolConfig, inputs: dict[str, Any], classify: Classify | None, *, probe: bool = False, builtin: bool = False) -> tuple[Any, SearchResult]:
    if not builtin:
        # An empty selection must not fall through to an adapter's environment
        # lookup and charge an unrelated installation key.
        key = resolve_api_key((config.model_extra or {}).get("api_key"))
        if not key:
            return None, SearchResult("misconfigured", "api_key")
        config = config.model_copy(update={"api_key": SecretStr(key)})
    check = ResponseCheck(classify, probe)
    outcome = SearchResult("ok")

    def failed(kind: str, status: int | str | None) -> None:
        nonlocal outcome
        if check.status is None and type(status) is int:
            check.match(status, {})
        outcome = SearchResult(kind, check.status if check.status is not None else status, check.sign)

    try:
        # First import may initialize an SDK. Keep it off the event loop.
        tool = await asyncio.to_thread(resolve_variable, config.use, BaseTool)
        if tool.name != config.name or not getattr(tool, "coroutine", None):
            return None, SearchResult("misconfigured")
        parameters = inspect.signature(tool.coroutine).parameters
        arguments = {k: v for k, v in inputs.items() if k in parameters and v is not None}
        guarded = guard_search_tool(tool, config.use, config.model_extra, on_failure=failed)
        # Provider config reads may happen in a worker thread. Use the same
        # task-local override as runs, with a fresh lookup index on the copy.
        parent = peek_loaded_app_config()
        scoped = parent.model_copy(update={"tools": [config]}) if parent is not None else AppConfig.model_construct(tools=[config])
        push_current_app_config(scoped._build_name_indexes())
        token = current_check.set(check)
        try:
            # Calling the coroutine directly keeps the outer tool's trace,
            # error status and tool call ID. No provider sub-call is emitted.
            reply = await guarded.coroutine(**arguments)
        finally:
            current_check.reset(token)
            pop_current_app_config()
        if inputs.get("time_range") and "time_range" not in parameters:
            reply = _annotate(reply)
        return reply, outcome
    except ToolException:
        return None, outcome
    except GraphBubbleUp:
        raise
    except Exception:
        return None, SearchResult("error")


async def check_search(config: ToolConfig, *, classify: Classify | None = None) -> SearchResult:
    """Probe the selected adapter directly without exposing a user's query."""
    if config.name != "web_search":
        raise ValueError("A search check requires web_search")
    probe = config.model_copy(update={"timeout": 30, "max_results": 1, "max_retries": 0})
    builtin = config.use == "deerflow.community.searxng.tools:web_search_tool"
    _, outcome = await _attempt(probe, {"query": "weather"}, classify, probe=True, builtin=builtin)
    return outcome


def routed_search_tool(
    builtin: ToolConfig,
    selected: ToolConfig | None = None,
    *,
    observe: Observe | None = None,
    classify: Classify | None = None,
    resolve: Resolve | None = None,
) -> BaseTool:
    """Bind the built-in schema. A resolver supplies a fresh selection and observer for each call."""
    tool = resolve_variable(builtin.use, BaseTool)
    name = builtin.name
    if name != tool.name or name not in UNAVAILABLE_MESSAGES:
        raise ValueError("Invalid built-in search tool")
    signature = inspect.signature(tool.coroutine)
    unavailable = UNAVAILABLE_MESSAGES[name]

    @functools.wraps(tool.coroutine)
    async def route(*args, **kwargs):
        chosen, record, match = selected, observe, classify
        if resolve is not None:
            try:
                chosen, record, match = await resolve()
            except GraphBubbleUp:
                raise
            except Exception:
                chosen, record, match = None, None, None
        inputs = signature.bind(*args, **kwargs).arguments
        observations = []
        if chosen is not None and chosen.name == name:
            reply, result = await _attempt(chosen, inputs, match)
            observations.append((False, result))
        else:
            reply = None
        if reply is None:
            reply, result = await _attempt(builtin, inputs, None, builtin=True)
            observations.append((True, result))
        if record is not None:
            for local, result in observations:
                if result.kind == "busy":
                    continue
                try:
                    await record(local, result)
                except GraphBubbleUp:
                    raise
                except Exception:
                    # Health reporting is independent of the tool answer.
                    continue
        if reply is None:
            raise ToolException(unavailable)
        return reply

    updates = {"handle_tool_error": unavailable, "coroutine": route, "func": make_sync_tool_wrapper(route, name, logged_errors=(ToolException,))}
    if name == "web_search":
        updates["description"] = tool.description.replace(" using SearXNG", "")
    return tool.model_copy(update=updates)
