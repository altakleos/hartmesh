"""Memory tools: the five of the tool-driven memory mode, and ``look_up_tool`` for the usual mode.

Exposes memory_search, memory_get, memory_add, memory_update, memory_delete as
LangChain @tool functions the model can call directly.

When memory.mode == "tool", these tools are registered on the agent. Most
backends omit MemoryMiddleware so the model drives persistence; a backend that
sets ``requires_passive_writes_in_tool_mode`` retains conversation writes while
the tools provide query-aware recall.

Backend-agnostic: every tool goes through the ``MemoryManager`` ABC
(:func:`~deerflow.agents.memory.reach.for_run_sync`) -- ``search``/``get_memory`` are tier-2 methods;
``create_fact``/``update_fact``/``delete_fact`` are tier-3 hooks with a default
``raise NotImplementedError`` (unsupported -> the tool catches it and returns a
JSON ``error`` instead of crashing). So tool mode works for any backend that
overrides those ops (DeerMem does; noop inherits the raises -> errors).
"""

import asyncio
import html
import json
import logging
from collections.abc import Callable, Iterable
from datetime import date
from itertools import accumulate
from typing import Any, NamedTuple

from langchain.tools import tool
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool
from langgraph.types import Command
from pydantic import ValidationError

from deerflow.agents.memory import reach
from deerflow.agents.memory.lookups import run_lookups
from deerflow.agents.memory.manager import OTHERS, QUESTION_CHARS, WITH_PERSON, MemoryFull, MemoryManager, MemoryManagerError, MemoryReadError, backend_can_look_up, memory_read_failures_are_fatal
from deerflow.agents.memory.read_lifetime import reading
from deerflow.config.memory_config import MemoryConfig, get_memory_config
from deerflow.runtime.user_context import resolve_runtime_user_id
from deerflow.tools.types import Runtime
from deerflow.utils.messages import REPLIES_DO_NOT_TEACH_CHANNEL

logger = logging.getLogger(__name__)

# As much as another tool's result may have before a file takes the rest (``tool_output``).
_ANSWER_CHARS = 12_000
# One search in the usual mode.
_MOST_RESULTS, _RESULT_TOKENS = 10, 1_500

# Said instead of the backend's own message, which can name the service.
_UNREADABLE = "The memory could not be read."


def _resolve_scope(runtime: Runtime | None = None) -> tuple[str | None, str]:
    """Resolve agent_name and user_id for tool handler scope.

    Tool execution receives user and agent metadata through LangGraph runtime
    context.  Prefer that channel over ContextVar fallback so persistence stays
    scoped correctly across request/task boundaries.
    """
    context = getattr(runtime, "context", None)
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, AgentExecution

    execution = context.get(AGENT_EXECUTION_CONTEXT_KEY) if isinstance(context, dict) else None
    if isinstance(execution, AgentExecution):
        return execution.definition.config["name"].lower(), execution.requester.subject_id
    agent_name = None
    if isinstance(context, dict) and context.get("agent_name"):
        agent_name = str(context["agent_name"])
    return agent_name, resolve_runtime_user_id(runtime)


def _by_item(runtime: Runtime | None, manager: MemoryManager) -> bool:
    """Whether this memory's backend does one item without reading the others: any synth's, and a person's kept as items."""
    from deerflow.agent_instances.conversations import execution_of

    if execution_of(runtime) is None:
        return getattr(manager, "shows_items", False) is True
    return type(manager).add_item is not MemoryManager.add_item


def _reply_of(runtime: Runtime | None) -> str | None:
    """The id of the reply this call stands in, for the item to say where it comes from."""
    state, call = getattr(runtime, "state", None), getattr(runtime, "tool_call_id", None)
    messages = state.get("messages") if isinstance(state, dict) else None
    for message in reversed(messages or []):
        if call and any(made.get("id") == call for made in getattr(message, "tool_calls", None) or []):
            return message.id
    return None


def _of_run(runtime: Runtime, **whose: Any) -> MemoryManager:
    """``reach.for_run_sync``; ``MemoryReadError`` while the backend cannot be built."""
    try:
        return reach.for_run_sync(runtime, **whose)
    except Exception as error:
        if not reach.unbuilt(error):
            raise
        raise MemoryReadError(_UNREADABLE) from None


def _memory_content_key(content: str) -> str:
    return content.strip().casefold()


class _PrivateResult(NamedTuple):
    text: str


def _kept_in_run(runtime: Runtime, own: BaseTool, look: Callable[..., str | _PrivateResult], **given: Any) -> str | ToolMessage | Command:
    """Answer a lookup so that question and answer stay in the run (``lookups.py``), where the host keeps them there.

    The call then arrives without its question, which the run has by the call's id.
    """
    lookups = run_lookups(runtime)
    if lookups is None or not lookups.keeps(call_id := runtime.tool_call_id, runtime.state):
        result = look(runtime, **given)
        return json.dumps({"error": _UNREADABLE}) if isinstance(result, _PrivateResult) else result
    try:
        asked = own.tool_call_schema.model_validate(lookups.question(call_id)).model_dump()
    except ValidationError as error:
        # Also for a call of a run that ended before its answer: only that run knew the question.
        return lookups.found(call_id, json.dumps({"error": str(error)}), name=own.name)
    try:
        result = look(runtime, **asked)
        if isinstance(result, _PrivateResult):
            # The empty result and the restriction on learning belong to the same checkpoint.
            lookups.apart = True
            saved = lookups.found(call_id, _fitting(result.text), name=own.name)
            return Command(update={"messages": [saved], REPLIES_DO_NOT_TEACH_CHANNEL: True})
        answer = _fitting(result)
    except MemoryReadError:
        raise  # The run must not go on; the text is ours.
    except Exception as error:  # Raised, its text would be saved as the result and logged.
        logger.error("%s failed (%s)", own.name, type(error).__name__)
        answer = json.dumps({"error": _UNREADABLE})
    return lookups.found(call_id, answer, name=own.name)


def _fitting(answer: str) -> str:
    """*answer* cut to what goes into a request: no file takes the rest of it."""
    if len(answer) <= _ANSWER_CHARS:
        return answer
    results = json.loads(answer).get("results") or []
    sizes = accumulate(len(json.dumps(result, ensure_ascii=False)) + 2 for result in results)
    kept = [result for result, size in zip(results, sizes, strict=True) if size <= _ANSWER_CHARS]
    if not kept:
        return answer[:_ANSWER_CHARS]
    return json.dumps({"results": kept, "count": len(kept), "left_out": len(results) - len(kept)}, ensure_ascii=False)


def _search_tool(function):
    search = tool("memory_search", parse_docstring=True)(function)

    async def offload(*args, **kwargs):
        with reading():
            return await asyncio.to_thread(function, *args, **kwargs)

    search.coroutine = offload
    return search


@_search_tool
def memory_search_tool(
    runtime: Runtime,
    query: str,
    category: str | None = None,
    limit: int = 10,
) -> str:
    """Search existing facts by natural language query.

    Use this when you need to check what you already know about the user
    - their preferences, past corrections, context, or any stored facts.

    Args:
        query: Natural language query to match against fact content.
            Name the words that the fact is likely to contain, in any case.
        category: Optional category filter (e.g. "preference", "correction",
            "context"). Only facts with this exact category are returned.
        limit: Maximum results to return (default 10).

    Returns:
        JSON string with "results" and "count". Each result has the id that the other
        memory tools take, its text and its date, and "from" where there are several memories.
    """
    return _kept_in_run(runtime, memory_search_tool, _search, query=query, category=category, limit=limit)


def _with_ids(runtime: Runtime, manager: MemoryManager, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the two lookups of the tool mode tell of *facts*: the same as in the usual mode, and the id, which the tools that change and delete take.

    The facts of a backend that cannot search several memories are given as they are.
    """
    if not backend_can_look_up(get_memory_config().manager_class):
        return facts
    whose = _whose_in(runtime, manager)
    return [{"id": fact.get("id"), **_told(fact, whose(fact))} for fact in facts]


def _search(runtime: Runtime, *, query: str, category: str | None, limit: int) -> str:
    agent_name, user_id = _resolve_scope(runtime)
    try:
        manager = _of_run(runtime, user_id=user_id, agent_name=agent_name)
        results = manager.search(
            query[:QUESTION_CHARS],
            top_k=limit,
            user_id=user_id,
            agent_name=agent_name,
            category=category,
        )
        results = _with_ids(runtime, manager, results)
        return json.dumps({"results": results, "count": len(results)}, ensure_ascii=False)
    except Exception as exc:
        logger.error("memory_search_tool failed (%s)", type(exc).__name__)
        return json.dumps({"error": str(exc)})


@_search_tool
def look_up_tool(runtime: Runtime, query: str) -> str:
    """Search what you remember about the person, their work and earlier conversations.

    The memory you were given at the start may not hold everything.

    Args:
        query: What you are looking for. Include names or other words likely to appear in the note.
    """
    return _kept_in_run(runtime, look_up_tool, _look_up, query=query)


def _look_up(runtime: Runtime, *, query: str) -> str | _PrivateResult:
    """The answer for the model: what was found, that nothing was, or that the memory could not be read."""
    lookups = run_lookups(runtime)
    if lookups is not None and not lookups.may_search():
        return json.dumps({"note": "No more searches in this reply. Answer with what you have, and say that there may be more."})
    config = get_memory_config()
    if not config.enabled or not config.injection_enabled:
        return json.dumps({"error": _UNREADABLE})  # Switched off while the run went on.
    try:
        return search_for_run(runtime, query)
    except Exception as error:
        logger.error("A run could not search its memory (%s)", type(error).__name__)
        if isinstance(error, MemoryManagerError) and memory_read_failures_are_fatal(config.manager_class, config.backend_config):
            raise MemoryReadError(_UNREADABLE) from None
        return json.dumps({"error": _UNREADABLE})


def search_for_run(runtime: Runtime, query: str, limit: int = _MOST_RESULTS) -> str | _PrivateResult:
    """What a run finds in the memories it may read (``reach.readable``), as it is told to the model. Raises if they cannot be read."""
    agent_name, user_id = _resolve_scope(runtime)
    manager = _of_run(runtime, user_id=user_id, agent_name=agent_name)
    query = query[:QUESTION_CHARS]
    partial_read = False
    # Only the host's protected tool result can also stop the reply from teaching the synth.
    lookups = run_lookups(runtime)
    if lookups is not None and lookups.offered and any(memory.kind == WITH_PERSON for memory in reach.readable(runtime, user_id=user_id, agent_name=agent_name)):
        from deerflow.agent_instances.admitted_memory import AdmittedMemory
        from deerflow.agents.memory.copies import _writers

        source = manager if isinstance(manager, AdmittedMemory) else manager._storage
        hits, partial_read = source.look_up_with_person(query, limit)
        name = _writers(runtime.state.get("messages", [])).get(user_id, "the person you are answering")
        label = f"working with {' '.join(name.split())[:100]} alone"
        own = "this synth" if any(private for _, private in hits) else None
        results = [(_told(fact, label if private else own), private) for fact, private in hits if str(fact.get("content") or "").strip()]
    else:
        facts = manager.look_up(query, limit, user_id=user_id, agent_name=agent_name)
        whose = _whose_in(runtime, manager)
        results = [(_told(fact, whose(fact)), False) for fact in facts if str(fact.get("content") or "").strip()]
    if not results:
        if partial_read:
            raise MemoryReadError(_UNREADABLE)
        return json.dumps({"results": [], "note": "Nothing found for these words."})
    kept, room = [], _RESULT_TOKENS - 30
    personal = False
    for result, private in results:
        size = _tokens(result)
        while size > room and not kept:  # The best one is cut, not left out.
            result = {**result, "text": result["text"][: len(result["text"]) * room // size - 2] + "…"}
            size = _tokens(result)
        if size > room:
            break
        kept.append(result)
        personal |= private
        room -= size
    left_out = len(results) - len(kept)
    answer = {"results": kept, **({"left_out": left_out} if left_out else {})}
    if partial_read:
        answer["note"] = "One memory could not be read."
    text = json.dumps(answer, ensure_ascii=False)
    return _PrivateResult(text) if personal else text


def _whose_in(runtime: Runtime, manager: MemoryManager) -> Callable[[dict[str, Any]], str | None]:
    """Says of a fact whose it is, or nothing where this run reads one memory."""
    from deerflow.agent_instances.conversations import execution_of
    from deerflow.agents.memory.manager import current_memory_execution

    # Private synth hits already carry their source. Only a person's own run can read other agents.
    if execution_of(runtime) is not None or current_memory_execution() is not None:
        return lambda fact: None
    agent_name, user_id = _resolve_scope(runtime)
    # Only a backend that keeps items reads a person's other memories beside the run's own.
    several = getattr(manager, "shows_items", False) is True and any(memory.kind == OTHERS for memory in reach.readable(runtime, user_id=user_id, agent_name=agent_name))
    return lambda fact: _whose(fact, agent_name) if several else None


def _whose(fact: dict[str, Any], own: str | None) -> str:
    """Which of a person's memories a fact is in; the run's is that of *own*, or the main chat's."""
    from deerflow.agents.memory.database_storage import DEFAULT_AGENT_BUCKET, other_memory

    agent = other_memory(str(fact.get("id"))) or own or DEFAULT_AGENT_BUCKET
    return "main chat" if agent == DEFAULT_AGENT_BUCKET else agent


def _told(fact: dict[str, Any], whose: str | None) -> dict[str, str]:
    """A fact as the model reads it: its text on one line and escaped, as in the memory it is given, its date, and where there are several memories *whose* it is."""
    told = {"text": html.escape(" ".join(str(fact.get("content") or "").split()), quote=False)}
    try:
        told["date"] = date.fromisoformat(str(fact.get("createdAt"))[:10]).isoformat()
    except ValueError:
        pass  # A file or a service can bring anything.
    if whose is not None:
        told["from"] = html.escape(whose, quote=False)
    return told


def _tokens(result: dict[str, str]) -> int:
    """About how many tokens *result* takes, rather too many than too few, without a tokenizer that has to be downloaded."""
    text = json.dumps(result, ensure_ascii=False)
    return (len(text) + 3 * sum(not character.isascii() for character in text)) // 4 + 2


@tool("memory_get", parse_docstring=True)
def memory_get_tool(runtime: Runtime, fact_id: str) -> str:
    """Read one stored fact by its exact ID in the current user and agent scope.

    Use this to revisit a fact whose ID you already know from memory_search
    or memory_add. Use memory_search when you do not know the ID.

    Args:
        fact_id: Exact fact ID returned by memory_search or memory_add.

    Returns:
        JSON string with "fact": its id, text and date, and "from" where there are several memories.
        Missing facts and unsupported backends return "error".
    """
    return _kept_in_run(runtime, memory_get_tool, _get, fact_id=fact_id)


def _get(runtime: Runtime, *, fact_id: str) -> str:
    agent_name, user_id = _resolve_scope(runtime)
    try:
        manager = _of_run(runtime, user_id=user_id, agent_name=agent_name)
        if agent_name is not None and not reach.manages_one_agent(manager):
            return json.dumps({"error": f"memory backend {type(manager).__name__} does not support agent-scoped memory reads"})
        try:
            if _by_item(runtime, manager):
                fact = manager.read_item(fact_id, user_id=user_id, agent_name=agent_name)
                return json.dumps({"error": f"Fact not found: {fact_id}"}, ensure_ascii=False) if fact is None else json.dumps({"fact": _with_ids(runtime, manager, [fact])[0]}, ensure_ascii=False)
            memory = manager.get_memory(user_id=user_id, agent_name=agent_name)
        except NotImplementedError:
            return json.dumps({"error": f"memory backend {type(manager).__name__} does not support get_memory"})
        except MemoryReadError:
            return json.dumps({"error": _UNREADABLE})
        for fact in memory.get("facts", []):
            if fact.get("id") == fact_id:
                return json.dumps({"fact": _with_ids(runtime, manager, [fact])[0]}, ensure_ascii=False)
        return json.dumps({"error": f"Fact not found: {fact_id}"})
    except Exception as exc:
        logger.error("memory_get_tool failed (%s)", type(exc).__name__)
        return json.dumps({"error": str(exc)})


@tool("memory_add", parse_docstring=True)
def memory_add_tool(
    runtime: Runtime,
    content: str,
    category: str = "context",
    confidence: float = 0.7,
) -> str:
    """Store a new fact about the user or conversation context.

    Use this when the user shares something worth remembering for future
    conversations - preferences, corrections, personal details, work context.
    The fact persists across sessions and will be available via memory_search
    and automatic context injection.

    Args:
        content: The fact text to remember. Be specific and factual.
        category: Category label for organization (default "context").
            e.g. "preference", "correction", "behavior", "personal".
        confidence: How certain you are about this fact, 0.0-1.0
            (default 0.7). Use higher values for explicit user statements,
            lower for inferences.

    Returns:
        JSON string with "fact_id" and "status": "added".
        On duplicate content, returns "error" with explanation.
    """
    agent_name, user_id = _resolve_scope(runtime)
    try:
        normalized_content = content.strip()
        if not normalized_content:
            return json.dumps({"error": "empty content"})
        content_key = _memory_content_key(normalized_content)
        manager = _of_run(runtime, user_id=user_id, agent_name=agent_name, write=True)
        if _by_item(runtime, manager):
            added = manager.add_item(normalized_content, category, confidence, message=_reply_of(runtime), agent_name=agent_name, user_id=user_id).item
            if added is None:
                return json.dumps({"error": "Fact was not stored: the memory is full (memory.max_facts), and nothing in it may be dropped"})
            return json.dumps({"fact_id": added["id"], "status": "added"})
        existing_facts = manager.get_memory(agent_name=agent_name, user_id=user_id).get("facts", [])
        # Fast-path duplicate rejection to spare a write attempt in the common
        # case. The authoritative check lives in the backend's create critical
        # section (DeerMem re-checks against a fresh snapshot on every
        # revision-conflict retry in create_memory_fact), so concurrent tool
        # calls for the same user cannot both store the same content.
        if any(_memory_content_key(str(fact.get("content", ""))) == content_key for fact in existing_facts):
            return json.dumps({"error": "Duplicate fact"})

        # create_fact returns (memory_data, fact_id) -- use the id directly rather
        # than re-deriving it by content matching (which would couple the tool to
        # the backend's content normalization and could misreport a storage cap).
        # Unsupported backends raise NotImplementedError (tier-3 default) -> JSON error.
        try:
            _memory_data, fact_id = manager.create_fact(
                normalized_content,
                category=category,
                confidence=confidence,
                agent_name=agent_name,
                user_id=user_id,
            )
        except NotImplementedError:
            return json.dumps({"error": f"memory backend {type(manager).__name__} does not support create_fact"})
        if fact_id is None:
            # The configured max_facts policy evicted the new fact; report the
            # capacity result instead of a dangling id.
            return json.dumps({"error": "Fact was not stored because the configured memory.max_facts capacity policy evicted it"})
        return json.dumps({"fact_id": fact_id, "status": "added"})
    except MemoryReadError:
        return json.dumps({"error": _UNREADABLE})
    except ValueError as exc:
        return json.dumps({"error": str(exc)})
    except Exception as exc:
        logger.exception("memory_add_tool failed")
        return json.dumps({"error": str(exc)})


# Tool mode exposes explicit CRUD, not the passive staleness-review path.
# The staleness age/category/removal-count guardrails protect automatic
# middleware cleanup; tool-mode operators opt into model-directed updates
# and deletes. The docs call out this difference for configuration review.


@tool("memory_update", parse_docstring=True)
def memory_update_tool(
    runtime: Runtime,
    fact_id: str,
    content: str | None = None,
    category: str | None = None,
    confidence: float | None = None,
) -> str:
    """Update an existing fact. Only provided fields are changed; omitted
    fields stay as-is.

    Use this when a stored fact is outdated, incorrect, or needs refinement.
    First use memory_search to find the fact_id, then update it.

    Args:
        fact_id: Fact ID from memory_search results (required).
        content: New fact text (unchanged if omitted).
        category: New category (unchanged if omitted).
        confidence: New confidence score 0.0-1.0 (unchanged if omitted).

    Returns:
        JSON string with "fact_id" and "status": "updated".
        On invalid fact_id, returns "error" with explanation.
    """
    agent_name, user_id = _resolve_scope(runtime)
    try:
        manager = _of_run(runtime, user_id=user_id, agent_name=agent_name, write=True)
        if _by_item(runtime, manager):
            # Another fact can have this text already; then that one is left, and it is the one to go on with.
            changed = manager.change_item(fact_id, content, category, confidence, message=_reply_of(runtime), agent_name=agent_name, user_id=user_id).item
            return json.dumps({"fact_id": changed["id"], "status": "updated"})
        try:
            manager.update_fact(
                fact_id,
                content=content,
                category=category,
                confidence=confidence,
                agent_name=agent_name,
                user_id=user_id,
            )
        except NotImplementedError:
            return json.dumps({"error": f"memory backend {type(manager).__name__} does not support update_fact"})
        return json.dumps({"fact_id": fact_id, "status": "updated"})
    except KeyError:
        return json.dumps({"error": f"Fact not found: {fact_id}"})
    except (ValueError, MemoryFull) as exc:
        return json.dumps({"error": str(exc)})
    except MemoryReadError:
        return json.dumps({"error": _UNREADABLE})
    except Exception as exc:
        logger.exception("memory_update_tool failed")
        return json.dumps({"error": str(exc)})


@tool("memory_delete", parse_docstring=True)
def memory_delete_tool(runtime: Runtime, fact_id: str) -> str:
    """Delete a fact by its ID.

    Use this when a fact is no longer accurate or relevant. First use
    memory_search to find the fact_id, then delete it.

    Args:
        fact_id: Fact ID to delete (from memory_search results).

    Returns:
        JSON string with "fact_id" and "status": "deleted".
        On invalid fact_id, returns "error" with explanation.
    """
    agent_name, user_id = _resolve_scope(runtime)
    try:
        manager = _of_run(runtime, user_id=user_id, agent_name=agent_name, write=True)
        if _by_item(runtime, manager):
            manager.remove_item(fact_id, message=_reply_of(runtime), agent_name=agent_name, user_id=user_id)
            return json.dumps({"fact_id": fact_id, "status": "deleted"})
        try:
            manager.delete_fact(fact_id, agent_name=agent_name, user_id=user_id)
        except NotImplementedError:
            return json.dumps({"error": f"memory backend {type(manager).__name__} does not support delete_fact"})
        return json.dumps({"fact_id": fact_id, "status": "deleted"})
    except KeyError:
        return json.dumps({"error": f"Fact not found: {fact_id}"})
    except ValueError as exc:
        return json.dumps({"error": str(exc)})
    except MemoryReadError:
        return json.dumps({"error": _UNREADABLE})
    except Exception as exc:
        logger.exception("memory_delete_tool failed")
        return json.dumps({"error": str(exc)})


def get_memory_tools() -> list:
    """Return all memory tools for agent registration.

    Called by agent factory when memory.mode == "tool".
    """
    return [
        memory_search_tool,
        memory_get_tool,
        memory_add_tool,
        memory_update_tool,
        memory_delete_tool,
    ]


def usual_mode_tools(config: MemoryConfig) -> list[BaseTool]:
    """What a run has beside the memory it is given in the usual mode, if it is given any: the search, where the backend has one."""
    return [look_up_tool] if config.enabled and config.injection_enabled and config.mode == "middleware" and backend_can_look_up(config.manager_class) else []


def offers_look_up(tools: Iterable[Any]) -> bool:
    """Whether the search of the usual mode is among *tools*, and not a tool of the installation's own with its name."""
    return any(getattr(tool, "func", None) is look_up_tool.func for tool in tools)
