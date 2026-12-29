"""mem0 memory backend -- a stateless HTTP MemoryManager.

All state lives server-side in mem0 (dedup, extraction, storage): this backend
keeps no queue, watermark, or cache, so it is safe for multi-worker Gateway
deployments. A memory is kept under one mem0 ``user_id``, never ``agent_id``;
thread_id -> mem0 run_id. A manager from :meth:`Mem0Manager.bind` uses the text
of each name it was given. Without one a call is keyed by the account alone,
whichever agent it is about.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from math import isfinite
from typing import Any, ClassVar, Literal

from pydantic import PrivateAttr

# The contract -- the only `from deerflow` imports allowed in this backend folder.
from deerflow.agents.memory.manager import InstanceMemoryName, MemoryManager, MemoryManagerError, MemoryName, MemoryNotRemoved, MemoryReadError, PersonMemoryName
from deerflow.agents.memory.names import memory_text

from .client import Mem0APIError, Mem0Client, Mem0ResponseError
from .config import Mem0Config
from .message_filtering import extract_message_text, filter_messages_for_memory

logger = logging.getLogger(__name__)

_ROLE_MAP = {"human": "user", "ai": "assistant"}
# mem0's deletion takes one id, so a removal is one request for each name.
_DELETIONS_AT_A_TIME = 8
# The most results mem0 gives for one search.
_SEARCH_LIMIT = 1000


def _account(user_id: str | None) -> str | None:
    """The account's id as mem0's ``user_id``, or None without one.

    mem0 reads ``*`` as everybody, and an id of blanks as no restriction.
    """
    if not user_id:
        return None
    if user_id.strip() in ("", "*"):
        raise MemoryManagerError("This is not the id of one account")
    return user_id


def _build_filters(
    *,
    user_id: str | dict[str, list[str]] | None = None,
    run_id: str | None = None,
) -> dict[str, Any] | None:
    """Build a mem0 ``filters`` object from the available identity parts.

    Returns None when no entity id is available (mem0 requires at least one).
    """
    parts: list[dict[str, Any]] = []
    if user_id:
        parts.append({"user_id": user_id})
    if run_id:
        parts.append({"run_id": run_id})
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return {"AND": parts}


class _InvalidRecord(Mem0ResponseError):
    """Keep a bounded record reference separate from arbitrary backend errors."""

    def __init__(self, record: dict[str, Any], message: str) -> None:
        record_id = record.get("id")
        # Never stringify containers or truncate into a different ID.
        self.record_id = record_id if type(record_id) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", record_id) else "<unavailable>"
        super().__init__(f"{message} (record id={self.record_id})")


def _deduplicate_context_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep first occurrences, reporting unusable remote IDs as read failures."""
    seen: set[Any] = set()
    unique: list[dict[str, Any]] = []
    for record in records:
        record_id = record.get("id")
        try:
            if record_id in seen:
                continue
            seen.add(record_id)
        except TypeError:
            raise _InvalidRecord(record, "mem0 memory field id must be a scalar") from None
        unique.append(record)
    return unique


def _to_fact(record: dict[str, Any]) -> dict[str, Any]:
    """Map a mem0 record to the backend-neutral fact shape consumed by the
    host (agents/memory/tools.py): id/content/category/confidence/createdAt/
    source. mem0's relevance score doubles as confidence."""
    categories = record.get("categories")
    if categories is None:
        categories = []
    if not isinstance(categories, list) or any(not isinstance(category, str) for category in categories):
        raise _InvalidRecord(record, "mem0 memory field categories must be a list of strings")
    metadata = record.get("metadata")
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise _InvalidRecord(record, "mem0 memory field metadata must be an object")
    score = record.get("score")
    try:
        confidence = float(0.0 if score is None or score == "" else score)
    except (TypeError, ValueError, OverflowError):
        # Remote field values can contain private data; do not echo the value
        # or retain the conversion exception in the user-visible error chain.
        raise _InvalidRecord(record, "mem0 memory field score must be a finite number") from None
    if not isfinite(confidence):
        raise _InvalidRecord(record, "mem0 memory field score must be a finite number")
    return {
        "id": str(record.get("id", "")),
        "content": str(record.get("memory", "")),
        "category": str(categories[0]) if categories else "context",
        "confidence": confidence,
        "createdAt": str(record.get("created_at", "")),
        "source": str(metadata.get("source", "")),
    }


class Mem0Manager(MemoryManager):
    """MemoryManager backed by the mem0 Platform API (or compatible server)."""

    # search() is overridden below -> flag must be True (contract invariant);
    # this also enables memory mode="tool".
    supports_search: ClassVar[bool] = True
    # Calls that name a custom agent are accepted. Bound, the agent has a memory
    # of its own; unbound, a read answers with the account's whole memory and a
    # clear is refused. Fact CRUD continues to return the base 501.
    supports_agent_scoped_management: ClassVar[bool] = True
    # mem0 extracts/deduplicates facts from full conversations through add();
    # its fact CRUD hooks are intentionally unsupported, so tool mode retains
    # passive writes while exposing query-aware search.
    requires_passive_writes_in_tool_mode: ClassVar[bool] = True

    _config: Mem0Config = PrivateAttr()
    _client: Any = PrivateAttr(default=None)  # Mem0Client; tests inject a fake
    _may_write: Any = PrivateAttr(default=None)  # The host's ``(user_id) -> bool``: False once the account was deleted.

    # Set on a bound manager only: the texts it reads, and what it writes to.
    _read: tuple[str, ...] | None = PrivateAttr(default=None)
    _write: MemoryName | None = PrivateAttr(default=None)

    def model_post_init(self, __context: Any) -> None:
        self._config = Mem0Config.from_backend_config(self.backend_config)
        self._client = Mem0Client(
            base_url=self._config.base_url,
            api_key=self._config.resolve_api_key(),
            timeout_seconds=self._config.timeout_seconds,
        )

    @classmethod
    def from_config(
        cls,
        backend_config: dict[str, Any] | None = None,
        *,
        mode: Literal["middleware", "tool"] = "middleware",
        **host_hooks: Any,
    ) -> Mem0Manager:
        """Build the manager; ``fail_fast`` startup policy auth-checks via ping."""
        mgr = cls(backend_config=backend_config, mode=mode)
        mgr._may_write = host_hooks.get("may_write")
        if mgr._config.startup_policy == "fail_fast":
            mgr._client.ping()
        return mgr

    def close(self) -> None:
        """Release the underlying HTTP connection pool."""
        self._of_the_backend("close")
        self._client.close()

    # ── Memories by name ─────────────────────────────────────────────────
    def bind(self, *, write: MemoryName | None, read: Sequence[MemoryName]) -> Mem0Manager:
        """A manager for these memories, on the same client and connection pool."""
        texts = tuple(dict.fromkeys(memory_text(name) for name in read))
        if not texts:
            raise ValueError("Nothing to read was named")
        if write is not None:
            memory_text(write)
        bound = self.model_copy()  # shallow, and without building another client
        bound._read = texts
        bound._write = write
        return bound

    def remove(self, names: Sequence[MemoryName]) -> None:
        """Delete everything under every name, several at a time."""
        names = tuple(names)
        if not names:
            return
        with ThreadPoolExecutor(max_workers=min(_DELETIONS_AT_A_TIME, len(names)), thread_name_prefix="mem0-remove") as pool:
            removed = list(pool.map(self._removed, names))
        left = [name for name, done in zip(names, removed) if not done]
        if left:
            raise MemoryNotRemoved(left)

    def _removed(self, name: MemoryName) -> bool:
        # Whatever goes wrong counts as not removed, and the other names are still tried.
        try:
            self._client.delete_all_memories(user_id=memory_text(name))
        except Exception as e:  # noqa: BLE001
            logger.warning("mem0 did not delete a memory (%s)", e if isinstance(e, Mem0ResponseError) else type(e).__name__)
            return False
        return True

    def _of_the_backend(self, operation: str) -> None:
        if self._read is not None:
            raise MemoryManagerError(f"{operation} is asked of the backend, not of a bound manager")

    def shutdown_flush(self, timeout: float) -> bool:
        self._of_the_backend("shutdown_flush")
        return super().shutdown_flush(timeout)

    def forget_thread(self, thread_id: str) -> bool:
        self._of_the_backend("forget_thread")
        return super().forget_thread(thread_id)

    def cancel_by_agent(self, agent_name: str | None = None, *, user_id: str | None = None) -> int:
        self._of_the_backend("cancel_by_agent")
        return super().cancel_by_agent(agent_name, user_id=user_id)

    def warm(self) -> bool | None:
        self._of_the_backend("warm")
        return super().warm()

    def _scope(self, user_id: str | None) -> str | dict[str, list[str]] | None:
        """What to filter mem0's ``user_id`` by."""
        if self._read is None:
            return _account(user_id)
        return self._read[0] if len(self._read) == 1 else {"in": list(self._read)}

    @classmethod
    def read_failures_are_fatal_for_config(
        cls,
        backend_config: dict[str, Any] | None,
    ) -> bool:
        return Mem0Config.from_backend_config(backend_config).read_policy == "fail_closed"

    # ── Error policies ───────────────────────────────────────────────────
    def _read_or_fallback(self, fallback: Any, fn: Any) -> Any:
        try:
            return fn()
        except Mem0APIError as e:
            if self._config.read_policy == "fail_open":
                diagnostic = e if isinstance(e, Mem0ResponseError) else type(e).__name__
                logger.warning("mem0 read failed (%s); continuing without memory", diagnostic)
                return fallback
            if isinstance(e, _InvalidRecord):
                logger.error("mem0 read failed (record id=%s)", e.record_id)
            raise MemoryReadError(f"mem0 read failed: {e}") from e

    def _write_or_drop(self, fn: Any) -> None:
        try:
            fn()
        except Mem0APIError as e:
            if self._config.write_policy == "log_and_drop":
                logger.warning("mem0 write failed (%s); dropping update", e)
                return
            raise MemoryManagerError(f"mem0 write failed: {e}") from e

    def _delete_all(self, user_id: str | None, agent_name: str | None) -> None:
        """Delete what an account has, for the calls that are not bound.

        Whatever ``write_policy`` says: whoever asks for a deletion is never told it is done when mem0 refused it.
        """
        if self._read is not None:
            raise NotImplementedError("A bound manager does not clear; ask remove() of the backend")
        if not user_id and not agent_name:
            return
        # One agent's alone cannot be told from the rest under the account's id.
        if agent_name is not None:
            raise NotImplementedError("mem0 cannot clear one agent's memory alone")
        account = _account(user_id)
        try:
            self._client.delete_all_memories(user_id=account)
        except Mem0APIError as e:
            raise MemoryManagerError(f"mem0 did not delete the memory: {e}") from e

    # ── Tier 1: write ────────────────────────────────────────────────────
    def add(
        self,
        thread_id: str,
        messages: list[Any],
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        """Submit the filtered conversation to mem0 for server-side extraction.

        Fire-and-forget: mem0 processes asynchronously (response event_id is
        not polled). ``thread_id`` maps to mem0 ``run_id`` and always satisfies
        mem0's at-least-one-entity-id requirement.
        """
        if self._read is None:
            account = owner = _account(user_id)
        elif self._write is None:
            raise MemoryManagerError("This manager is bound for reading only")
        else:
            account = memory_text(self._write)
            # may_write knows accounts only, so an instance's own memory is not asked about.
            owner = None if isinstance(self._write, InstanceMemoryName) else self._write.user_id
        kept = filter_messages_for_memory(messages)
        payload = [{"role": _ROLE_MAP[getattr(m, "type", "")], "content": extract_message_text(m).strip()} for m in kept if getattr(m, "type", "") in _ROLE_MAP]
        payload = [p for p in payload if p["content"]]
        asks = self._may_write is not None and (self._read is None or owner is not None)
        if not payload or (asks and not self._may_write(owner)):
            return
        self._write_or_drop(
            lambda: self._client.add_memories(
                messages=payload,
                user_id=account,
                run_id=thread_id,
            )
        )

    async def aadd(
        self,
        thread_id: str,
        messages: list[Any],
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        await asyncio.to_thread(
            self.add,
            thread_id,
            messages,
            agent_name=agent_name,
            user_id=user_id,
            trace_id=trace_id,
        )

    # ── Tier 1: read-inject ──────────────────────────────────────────────
    def get_context(
        self,
        user_id: str | None,
        *,
        agent_name: str | None = None,
        thread_id: str | None = None,
        query: str | None = None,
    ) -> str:
        """Query-less recall: this backend ignores the optional ``query``
        hint and injects the first top_k memories of mem0's listing.
        Query-aware recall is available via search() in mode="tool"."""
        filters = _build_filters(user_id=self._scope(user_id), run_id=thread_id)
        if filters is None:
            return ""
        top_k = self._config.top_k
        records = self._read_or_fallback(
            [],
            lambda: _deduplicate_context_records(
                self._client.list_memories(
                    filters=filters,
                    page_size=min(top_k, 200),
                    max_items=top_k,
                )
            ),
        )
        budget = self._config.max_injection_chars
        lines: list[str] = []
        used = 0
        shortest_line: int | None = None
        for record in records:
            text = str(record.get("memory") or "").strip()
            if not text:
                continue
            # Escape before the budget math so the length counted is the length
            # injected. The provider text renders into element-text position of
            # the lead-agent <memory> block, so a value like "</memory>" must not
            # pass through raw (DeerMem escapes the same block; see #4097).
            line = f"- {html.escape(text, quote=False)}"
            line_len = len(line)
            shortest_line = line_len if shortest_line is None else min(shortest_line, line_len)
            # Truncate on entry boundaries: keep only memories that fit whole
            # within the remaining budget (+1 for the joining newline), so the
            # injection never ends mid-entry with a dangling partial line. An
            # oversized entry is skipped -- a shorter later one may still fit.
            added = line_len if not lines else line_len + 1
            if used + added > budget:
                continue
            lines.append(line)
            used += added
        context = "\n".join(lines)
        if not context and shortest_line is not None:
            # Every recalled memory was longer than the configured budget.
            # Keep the entry-boundary guarantee and surface the config problem
            # with a warning rather than injecting a partial fact.
            logger.warning(
                "max_injection_chars=%d is smaller than the shortest recalled memory (%d chars); returning empty context",
                budget,
                shortest_line,
            )
        return context

    async def aget_context(
        self,
        user_id: str | None,
        *,
        agent_name: str | None = None,
        thread_id: str | None = None,
        query: str | None = None,
    ) -> str:
        return await asyncio.to_thread(
            self.get_context,
            user_id,
            agent_name=agent_name,
            thread_id=thread_id,
            query=query,
        )

    # ── Tier 2: search ───────────────────────────────────────────────────
    def search(
        self,
        query: str,
        top_k: int = 5,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        filters = _build_filters(user_id=self._scope(user_id))
        if filters is None:
            return []
        if category:
            parts = filters["AND"] if "AND" in filters else [filters]
            filters = {"AND": [*parts, {"categories": {"contains": category}}]}
        return self._read_or_fallback([], lambda: self._found(query, filters, top_k))

    def _found(self, query: str, filters: dict[str, Any], top_k: int, **more: Any) -> list[dict[str, Any]]:
        return [_to_fact(record) for record in self._client.search_memories(query=query, filters=filters, top_k=top_k, threshold=self._config.score_threshold, **more)]

    def look_up(self, query: str, top_k: int = 10, *, user_id: str | None = None, agent_name: str | None = None) -> list[dict[str, Any]]:
        """:meth:`search`, but a failed one is an error whatever ``failure_policy.read`` says."""
        filters = _build_filters(user_id=self._scope(user_id))
        if filters is None or not query.strip():
            return []
        try:
            return self._found(query, filters, top_k, require_results=True)
        except (Mem0APIError, ValueError) as e:
            # As in search_memories: either can quote what was sent or received.
            logger.warning("mem0 search failed (%s)", str(e) if isinstance(e, Mem0ResponseError) else type(e).__name__)
            raise MemoryReadError("The memory could not be read.") from None

    async def asearch(
        self,
        query: str,
        top_k: int = 5,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            self.search,
            query,
            top_k,
            user_id=user_id,
            agent_name=agent_name,
            category=category,
        )

    def search_memories(
        self,
        query: str,
        memories: Sequence[MemoryName],
        top_k: int = 5,
        *,
        category: str | None = None,
        instance_readers: Mapping[str, Callable[[], dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        """One search over all the names, ranked by mem0's score, then by memory and id.

        The names carry the numbers the host read, and the host has admitted every
        instance's memory, so ``instance_readers`` is not used. Whatever
        ``failure_policy.read`` says, a search that fails is an error and never a
        shorter answer.
        """
        named: dict[str, MemoryName] = {}
        for name in memories:
            named.setdefault(memory_text(name), name)
        if not query.strip() or top_k <= 0 or not named:
            return []
        texts = sorted(named)
        filters: dict[str, Any] = {"user_id": texts[0] if len(texts) == 1 else {"in": texts}}
        if category:
            filters = {"AND": [filters, {"categories": {"contains": category}}]}
        found: list[tuple[float, str, str, dict[str, Any]]] = []
        try:
            records = self._client.search_memories(query=query, filters=filters, top_k=min(top_k, _SEARCH_LIMIT), threshold=self._config.score_threshold, require_results=True)
            for record in records:
                owner, record_id = record.get("user_id"), record.get("id")
                if not isinstance(owner, str) or owner not in named:
                    raise Mem0ResponseError("mem0 search returned a result of no memory that was asked for")
                if not isinstance(record_id, str) or not record_id:
                    raise Mem0ResponseError("mem0 search returned a result without an id")
                fact = {**_to_fact(record), "memory": named[owner]}
                if not isinstance(named[owner], PersonMemoryName):
                    # It can name a conversation that only its people may know of.
                    del fact["source"]
                found.append((-fact["confidence"], owner, record_id, fact))
        except (Mem0APIError, ValueError) as e:
            # ValueError: a text that cannot be sent, or a number that cannot be read.
            # Either, like a transport error, can quote what was sent or received.
            diagnostic = str(e) if isinstance(e, Mem0ResponseError) else type(e).__name__
            logger.warning("mem0 search of several memories failed (%s)", diagnostic)
            raise MemoryReadError("The memory could not be read.") from None
        unique: dict[str, dict[str, Any]] = {}
        for _score, _owner, record_id, fact in sorted(found, key=lambda entry: entry[:3]):
            unique.setdefault(record_id, fact)
        return list(unique.values())[:top_k]

    # ── Tier 2: management ───────────────────────────────────────────────
    def get_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        filters = _build_filters(user_id=self._scope(user_id))
        if filters is None:
            return {"facts": []}
        # Somebody asked to see the memory, and an empty one would claim there is
        # none: ``failure_policy.read`` decides about what a run reads, not this.
        try:
            return {"facts": [_to_fact(record) for record in self._client.list_memories(filters=filters)]}
        except Mem0APIError as e:
            diagnostic = e if isinstance(e, Mem0ResponseError) else type(e).__name__
            logger.warning("mem0 read failed (%s); the memory is reported as unreadable", diagnostic)
            raise MemoryReadError(f"mem0 read failed: {e}") from e

    def export_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        return self.get_memory(user_id=user_id, agent_name=agent_name)

    def clear_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        """Clear the person's whole memory; one agent's alone is not supported."""
        self._delete_all(user_id, agent_name)
        return {"facts": []}

    def delete_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> None:
        self._delete_all(user_id, agent_name)
