"""Memory manager contract + pluggable backend factory.

This module is the shared, backend-agnostic core of the memory package. It
defines the :class:`MemoryManager` interface (9 methods) that every backend
implements, plus a singleton :func:`get_memory_manager` factory that resolves
the active backend from ``MemoryConfig.manager_class``.

Swap backend = drop a ``backends/<name>/`` folder exposing ``MANAGER_CLASS``
and set ``manager_class: <name>``. Nothing else in deer-flow changes.

Scope note: this phase is *pluggable only*, not black-box. Agent-side
conventions (``enabled`` gating at call sites, ``<memory>`` wrapping in
``_get_memory_context``) stay where they are; they are backend-agnostic and
do not impede pluggability.
"""

from __future__ import annotations

import importlib
import inspect
import json
import logging
import os
import sys
import threading
import time
from abc import abstractmethod
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.exc import SQLAlchemyError

from deerflow.agents.memory.pages import MemoryPage, PageMark, page_of, summaries_of
from deerflow.config.memory_config import get_memory_config
from deerflow.utils.messages import SENDER_KIND_HOST, SENDER_KIND_PERSON

logger = logging.getLogger(__name__)

# Backend packages live in <this dir>/backends/<name>/.
_BACKENDS_DIR = Path(__file__).parent / "backends"
# Sentinel attribute each backend's __init__ exposes (a MemoryManager subclass).
_MANAGER_CLASS_ATTR = "MANAGER_CLASS"

# How long a write waits for the answer whether its person may still get memory.
# Without one it is not written; the next turn feeds the conversation again.
_MAY_WRITE_SECONDS = 5.0

# Singleton instance + backend-registry cache (reset together by reset_memory_manager).
# _manager_lock guards get_memory_manager()'s double-checked init (multi-threaded).
_memory_manager: MemoryManager | None = None
_backends_cache: dict[str, type[MemoryManager]] | None = None
_manager_lock = threading.Lock()
# Signature of the host judging config the cached manager's judge was built
# from. ``memory.*`` is documented as hot-reloadable, but the manager singleton
# (and its injected judge) is constructed once; this lets get_memory_manager()
# rebuild only the judge when memory.prescreen / memory.signal_classification
# changes. None = no manager built yet (or reset).
_memory_judge_signature: str | None = None
# A build that failed: when, with which settings, and the class of its error. For this long,
# calls with the same settings raise an error of that class without trying: each attempt can
# wait for a service's time limit, and attempts take turns on _manager_lock, so the waits of
# callers would add up. A service that comes back is used at most this long after.
# The error itself is not kept: its traceback holds what its caller had at hand.
_BUILD_RETRY_SECONDS = 30.0

#: As much of a question as a search looks for. A ranking takes seconds for thousands of words.
QUESTION_CHARS = 2_000
_failed_build: tuple[float, tuple, type[Exception]] | None = None
_instance_execution = ContextVar("memory_instance_execution", default=None)


@contextmanager
def memory_execution_scope(execution):
    """Host-only binding, propagated into tool/prompt worker threads."""
    token = _instance_execution.set(execution)
    try:
        yield
    finally:
        _instance_execution.reset(token)


def current_memory_execution():
    return _instance_execution.get()


def context_query_kwargs(get_context: Callable[..., str], query: str | None) -> dict[str, str | None]:
    """Pass the optional hint only when a backend accepts that keyword.

    Older plugins need no signature change. An uninspectable callable keeps
    the old call contract; backend TypeErrors must never trigger a retry.
    """
    if query is None:
        return {}
    try:
        parameters = inspect.signature(get_context).parameters.values()
    except (TypeError, ValueError):
        return {}
    if any(parameter.kind == inspect.Parameter.VAR_KEYWORD or (parameter.name == "query" and parameter.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)) for parameter in parameters):
        return {"query": query}
    return {}


def takes_argument(operation: Callable[..., Any], name: str) -> bool:
    """Whether a backend's operation names this optional argument itself.

    ``**kwargs`` is not enough: such a backend may pass on, or refuse, what it does not know.
    """
    try:
        parameter = inspect.signature(operation).parameters.get(name)
    except (TypeError, ValueError):
        return False
    return parameter is not None and parameter.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)


class MemoryCallbacks:
    """Observability hooks for memory backends. Default implementations are
    no-ops; override the ones you need. The pre-LLM-call hook
    ``on_memory_llm_call`` mutates ``invoke_config`` before the LLM call so a
    tracer (e.g. langfuse) emits a span at the LLM boundary. (More hooks --
    post-extract / search / inject / error -- can be added when callers need
    them.)"""

    def on_memory_llm_call(
        self,
        invoke_config: dict[str, Any],
        *,
        thread_id: str | None,
        user_id: str | None,
        trace_id: str | None,
        model_name: str | None,
    ) -> None:
        """Pre-LLM-call: mutate ``invoke_config`` (e.g. merge trace metadata)
        before the backend invokes the model. Default: no-op."""

    def on_memory_llm_result(
        self,
        invoke_config: dict[str, Any],
        *,
        prompt: Any,
        response: Any,
        error: BaseException | None,
        duration_ms: float,
        model_name: str | None,
    ) -> None:
        """Post-LLM-call hook for host-owned observation. Default: no-op.

        This callback keeps the vendorable DeerMem backend independent from
        DeerFlow's extension API. It is invoked for both provider success and
        failure, and backend callers isolate exceptions raised by an
        implementation.
        """


class MemoryManagerError(RuntimeError):
    """Backend-neutral base error exposed at the MemoryManager boundary."""


class MemoryDuplicateFactIdError(ValueError):
    """A memory import contains more than one record for the same fact ID."""


class MemoryFull(MemoryManagerError):
    """A change would make an item lasting, but the memory has ``limit`` of them and none may go. Nothing was stored."""

    nothing_stored = True

    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__(f"The memory is full ({limit} items), and nothing in it may be dropped")


class MemoryTooLarge(MemoryManagerError):
    """An import has more items than one memory holds, which is ``limit``. Nothing of it was stored."""

    nothing_stored = True

    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__(f"A memory holds {limit} items at most")


class MemoryReadError(MemoryManagerError):
    """A required memory read failed, so callers must not continue without it.

    A subclass with ``run_goes_on`` allows a run to start without its memory; for
    every other reader the read has failed all the same.
    """

    run_goes_on = False


class MemoryConflictError(MemoryManagerError):
    """The requested write lost an optimistic-concurrency race."""


class MemoryCorruptionError(MemoryManagerError):
    """Persisted memory cannot be read safely."""


class MemoryNotTheirs(MemoryManagerError, ValueError):
    """The run may not do this with that memory. Nothing was read or changed; the text is one a model may see."""


@dataclass(frozen=True)
class PersonMemoryName:
    """The name of one memory of a person: the main chat's, or one custom agent's.

    ``agent_name=None`` is the main chat's. :meth:`MemoryManager.clear_memory` reads
    the same ``None`` as everything the person has, so do not unpack a name into it.

    ``number`` counts the clearings of this memory; ``None`` is its first name.
    A backend without :meth:`MemoryManager.bind` keeps one memory whatever it is.
    """

    user_id: str
    agent_name: str | None = None
    number: int | None = None


@dataclass(frozen=True)
class InstanceMemoryName:
    """The name of the one memory a persistent agent instance has, whoever talks to it.

    ``number`` is the memory's epoch, which starts at 1; ``None`` is its first name.
    """

    instance_id: str
    number: int | None = None


@dataclass(frozen=True)
class PersonInstanceMemoryName:
    """The name of what one person and one persistent instance have between them alone.

    It is the person's memory, whoever owns the instance, and in no answer about the
    person's others. ``number`` as in :class:`PersonMemoryName`.
    """

    user_id: str
    instance_id: str
    number: int | None = None


# No kind can cover a group of memories; ask with a list of names instead.
MemoryName = PersonMemoryName | InstanceMemoryName | PersonInstanceMemoryName


class MemoryNotRemoved(MemoryManagerError):
    """:meth:`MemoryManager.remove` could not delete everything; ``names`` is what is left."""

    names: tuple[MemoryName, ...]

    def __init__(self, names: Sequence[MemoryName]) -> None:
        self.names = tuple(names)
        super().__init__(f"Memory was not removed under {len(self.names)} name(s)")


@dataclass(frozen=True)
class MemoryItemAnswer:
    """What a change of one item gives back, with how many items the memory has now and its revision.

    ``item``: as whoever asks may see it; ``None`` if it was removed, or there was no room for it.
    ``elsewhere``: it is in this other memory of the person's, which had the same text already.
    """

    item: dict[str, Any] | None
    total: int
    revision: int
    elsewhere: PersonMemoryName | None = None


#: What a memory is to the run that may read it (``reach.readable``).
OWN, OTHERS, WITH_PERSON = "own", "others", "with_person"


# On the messages a run hands over to be learned, if it read its own memory only.
OWN_MEMORY_ONLY_KEY = "own_memory_only"


def reads_others(sender_kind: Any) -> bool:
    """Whether a run that answers a message of this kind reads the person's other memories as well: their own, or one the host starts for them."""
    return sender_kind in (SENDER_KIND_PERSON, SENDER_KIND_HOST)


class Readable(NamedTuple):
    """What a run may read. ``OWN``: the memory *name*, which is its own. ``OTHERS``: the person's other
    memories, their main chat's and those of their custom agents, whichever there are beside *name*.
    ``WITH_PERSON``: what the person of an instance's run has with it alone; whether that run may
    have it is asked again at every use.
    """

    kind: str
    name: MemoryName


@dataclass(frozen=True)
class MemoryReader:
    """Who uses a person's memory: the *person* on a page, who types what is added, or a run, in its *thread*.

    *reads* is what the run may read; without it, one memory as each call names it. A run that
    *changes* nothing was started by somebody the memory is not about. *run* is its id, and
    *asked_at* when the message it answers was sent, for a run that the host keeps no record of.
    """

    person: bool = False
    thread: str | None = None
    reads: tuple[Readable, ...] = ()
    changes: bool = True
    run: str | None = None
    asked_at: datetime | None = None


def bound_for(manager: MemoryManager, reader: MemoryReader) -> MemoryManager:
    """*manager* for one reader, if it gives each only what they may see."""
    return manager.read_by(reader) if getattr(manager, "shows_items", False) is True else manager


def _answer(document: dict[str, Any], item_id: str | None) -> MemoryItemAnswer:
    facts = document.get("facts") or []
    item = None if item_id is None else next((fact for fact in facts if fact.get("id") == item_id), None)
    return MemoryItemAnswer(item, len(facts), int(document.get("revision") or 0))


class MemoryManager(BaseModel):
    """Backend-neutral memory manager contract.

    A pydantic ``BaseModel`` (not a bare ``ABC``) so the contract gains field
    validation + serialization for free and shares the pydantic v2 type system
    with backend configs (e.g. ``DeerMemConfig``). Subclasses still MUST
    implement the ``@abstractmethod``s -- pydantic's ``ModelMetaclass`` derives
    from ``ABCMeta``, so unimplemented abstractmethods raise ``TypeError`` at
    instantiation (memory is persistent state; a backend missing ``add`` /
    ``get_context`` is a severe bug, caught at construction). Backend-private
    dependencies (storage / llm / queue / ...) are NOT fields -- they are
    ``PrivateAttr`` set in ``model_post_init`` (or ``from_config``), kept out of
    validation / serialization.

    Memories are bucketed per ``(agent_name, user_id)``; ``thread_id`` aligns
    with the deer-flow conversation thread. The contract is deliberately
    neutral so a third-party memory system can be adapted without deer-flow
    code changes:

    - :meth:`get_context` returns plain injection text; the *format* is the
      implementation's own choice and is NOT part of the contract (DeerMem
      does load + ``format_memory_for_injection``; another backend may do
      its own search + formatting).
    - :meth:`add` / :meth:`add_nowait` take raw conversation messages; any
      filtering / correction-/reinforcement-detection is the implementation's
      private concern (not on the contract).
    - No facts-model assumption: a backend need not store "facts" at all.

    Methods are tiered: tier-1 (``add`` / ``get_context``) are ``@abstractmethod``;
    tier-2 management ops and tier-3 optional hooks carry defaults (``raise
    NotImplementedError`` or a no-op) so a backend implements only what it
    supports. ``delete_memory`` / ``export_memory`` are dead contract (zero
    callers; ``/memory/export`` routes via ``get_memory``) kept available via the
    default raise.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    # Backend-private config (factory passes it through). Backends that need to
    # parse it (DeerMem -> DeerMemConfig) do so in model_post_init / from_config.
    # None is coerced to {} so zero-config ``Backend(backend_config=None)`` stays
    # valid (BaseModel would otherwise reject None for a dict field).
    backend_config: dict[str, Any] = Field(default_factory=dict)
    # Operation mode mirrors host ``MemoryConfig.mode`` ("middleware" | "tool");
    # the factory passes ``cfg.mode``. The invariant validator requires
    # tool-mode backends to support search.
    mode: Literal["middleware", "tool"] = "middleware"
    # Observability callbacks (optional; a ``MemoryCallbacks`` instance). The
    # factory injects ``LangfuseMemoryCallbacks`` so memory-LLM calls surface in
    # langfuse; None = no callbacks (direct construction / standalone). Backends
    # pass this to their LLM path and call ``on_memory_llm_call`` before invoke.
    callbacks: MemoryCallbacks | None = None

    @field_validator("backend_config", mode="before")
    @classmethod
    def _coerce_backend_config(cls, value: Any) -> dict[str, Any]:
        """Accept None (zero-config) as an empty dict; leave dicts untouched."""
        return value or {}

    # Search capability flag (ClassVar, not a field): set True iff the backend
    # overrides search(). The invariant validator checks the flag MATCHES whether
    # search() is actually overridden (type(self).search is not MemoryManager.search),
    # so the two can't drift -- required for mode="tool" (the agent calls
    # memory_search in tool mode, so a non-search backend is a misconfiguration
    # that fails fast at instantiation rather than silently returning empty
    # results). Default False: a new backend must explicitly opt in to tool mode.
    supports_search: ClassVar[bool] = False
    # Opt-in capability for Gateway management calls that name an agent scope.
    # The HTTP layer rejects a scoped read/write unless the backend declares
    # this flag, because accepting ``agent_name`` in a Python signature does
    # not prove that naming an agent is safe there. A backend that sets it keeps
    # a change to one agent from reaching other memory, by binding storage to
    # the agent or by refusing the change. A read need not be narrowed: mem0,
    # unbound, answers with the account's whole memory and refuses to clear one
    # agent. Backends that leave it False retain the unscoped management API and get
    # an explicit 501 for scoped management instead of silently operating on
    # the user's default/global bucket.
    supports_agent_scoped_management: ClassVar[bool] = False
    # Backends that rely on conversation-level extraction instead of fact CRUD
    # can retain MemoryMiddleware writes while tool mode supplies query-aware
    # search. Most backends keep tool mode fully model-directed.
    requires_passive_writes_in_tool_mode: ClassVar[bool] = False

    @classmethod
    def read_failures_are_fatal_for_config(
        cls,
        backend_config: dict[str, Any] | None,
    ) -> bool:
        """Honor legacy fail_closed using only in-memory config; do not perform I/O."""

        failure_policy = backend_config.get("failure_policy") if isinstance(backend_config, dict) else None
        return isinstance(failure_policy, dict) and failure_policy.get("read") == "fail_closed"

    @property
    def read_failures_are_fatal(self) -> bool:
        """Whether caller-owned timeouts must abort instead of degrading.

        Backends that require memory context override the class-level config
        resolver so this remains available before or after manager creation.
        The default honors legacy ``fail_closed``; other settings are permissive
        unless the backend overrides the config resolver.
        """

        return type(self).read_failures_are_fatal_for_config(self.backend_config)

    @model_validator(mode="after")
    def _check_invariants(self) -> MemoryManager:
        """Cross-field invariants every backend must satisfy at instantiation.

        Fires on the factory path AND when a backend is constructed directly
        (bypassing the factory), since it lives on the base model. DeerMem-private
        invariants (e.g. storage_path is a directory) stay on ``DeerMemConfig``.

        ``supports_search`` (ClassVar flag) must match whether ``search()`` is
        actually overridden, so the declarative flag can't drift from the
        implementation -- a backend that overrides ``search()`` but forgets
        ``supports_search = True`` (or sets the flag without overriding) is a bug
        caught at instantiation, not a misleading tool-mode rejection or a runtime
        ``NotImplementedError`` on the first ``memory_search`` call.
        """
        if (type(self).bind is MemoryManager.bind) != (type(self).remove is MemoryManager.remove):
            raise ValueError(f"{type(self).__name__} overrides only one of bind() and remove(); override the two together or leave both")
        search_overridden = type(self).search is not MemoryManager.search
        if type(self).supports_search != search_overridden:
            raise ValueError(
                f"{type(self).__name__}.supports_search={type(self).supports_search} "
                f"is inconsistent with search(): search() is "
                f"{'overridden' if search_overridden else 'inherited (not implemented)'}. "
                f"Set supports_search={search_overridden} on the backend to match."
            )
        if self.mode == "tool" and not search_overridden:
            raise ValueError(
                f"memory mode='tool' requires a backend that implements search(), but {type(self).__name__} does not override search(). Use mode='middleware' or a backend that overrides search() (and sets supports_search=True)."
            )
        return self

    # ── Tier 1: @abstractmethod ─────────────────────────────────────────
    # Every backend MUST implement these (write + read-inject are the backend's
    # fundamental duties). Missing one is a severe bug (memory is persistent
    # state) -- @abstractmethod catches it at instantiation. noop implements
    # them as no-op / "".
    @abstractmethod
    def add(
        self,
        thread_id: str,
        messages: list[Any],
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        """Queue a conversation for memory update (debounced, asynchronous).

        Args:
            thread_id: Conversation thread id.
            messages: Raw conversation messages; the implementation filters
                to user inputs + final assistant responses itself.
            agent_name: Per-agent bucket; ``None`` = global memory.
            user_id: Per-user bucket.
            trace_id: Request trace id captured for memory-LLM tracing.
        """

    @abstractmethod
    def get_context(
        self,
        user_id: str | None,
        *,
        agent_name: str | None = None,
        thread_id: str | None = None,
        query: str | None = None,
    ) -> str:
        """Return injection-ready memory text for the given bucket.

        ``query`` is an optional current-turn query hint. Backends that
        support query-aware ranking (DeerMem with
        ``retrieval_relevance_enabled``) may rank injected facts against it;
        other backends ignore it. ``None`` must preserve legacy behavior.

        Implementations load their memory and format it however they choose;
        the returned string is injected verbatim by call sites. Format
        parameters are the backend's own private config (received via
        ``backend_config`` at construction), NOT a host config on this method.

        The returned text lands in element-text position of the lead-agent
        ``<memory>`` block, so implementations must HTML-escape ``<``, ``>`` and
        ``&`` in any stored/remote value they render (e.g.
        ``html.escape(value, quote=False)``); otherwise a value like
        ``</memory>`` closes the block. DeerMem does this in
        ``deermem/core/prompt.py`` (see #4097); the bundled remote backends do it
        in their own formatters.

        Backends configured to tolerate read failures return an empty string.
        Backends configured to require memory context raise
        :class:`MemoryReadError`, which callers must propagate, and expose
        ``read_failures_are_fatal`` so caller-owned timeouts preserve the same
        policy before a backend call returns.
        """

    def context_with_note(
        self,
        user_id: str | None,
        *,
        agent_name: str | None = None,
        query: str | None = None,
        writers: Mapping[str, str] | None = None,
        note: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any] | None]:
        """:meth:`get_context` for a conversation that keeps the text, and a note of what is in it.

        The host keeps the note with the text, compares it with the memory at each start of a
        run, and asks again with the old *note* once something in the text no longer holds.
        *writers*: id and name of who has written there, who wrote last at the end.
        A backend that does not store single items has no note, and gives ``None``.
        """
        return self.get_context(user_id, agent_name=agent_name, **context_query_kwargs(self.get_context, query)), None

    # ── Tier 2: management ops with defaults ────────────────────────────
    # A backend that does not support an operation inherits the default (raise
    # ``NotImplementedError``) instead of having to write the raise. ``add_nowait``
    # defaults to delegating to ``add`` (a backend without a debounce queue has no
    # "immediate" vs "queued" distinction); ``shutdown_flush`` defaults to True (a
    # backend without a buffer has nothing to drain) so the host can call it
    # unconditionally. ``delete_memory`` / ``export_memory`` are dead contract
    # (zero callers; /memory/export routes via get_memory) -- the default raise
    # keeps them available without forcing backends to implement.
    def add_nowait(
        self,
        thread_id: str,
        messages: list[Any],
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
    ) -> None:
        """Queue a conversation for *immediate* memory update (emergency flush).

        Used right before summarization removes messages from state, so the
        content is captured instead of lost. Default: delegate to :meth:`add`
        (backends without a debounce queue override to enqueue with nowait
        priority).

        A backend that remembers how far it learned a conversation may name one more
        argument, ``conversation: list[Any] | None = None``, and only then gets it: the
        messages that go and those that stay, in the conversation's own order and
        redacted like ``messages``. It is ``None`` when that order is not known.
        """
        self.add(thread_id, messages, agent_name=agent_name, user_id=user_id)

    def search(
        self,
        query: str,
        top_k: int = 5,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search the bucket's memory for facts matching ``query``; return up to
        ``top_k`` ranked by relevance. ``category`` (optional) filters BEFORE the
        ``top_k`` slice so a category-scoped search is not starved by other
        categories' higher-ranked facts. Default: unsupported (raise); backends
        with retrieval override AND set ``supports_search = True`` (required for
        ``mode='tool'``)."""
        raise NotImplementedError(f"search not supported by {type(self).__name__}")

    def look_up(self, query: str, top_k: int = 10, *, user_id: str | None = None, agent_name: str | None = None) -> list[dict[str, Any]]:
        """:meth:`search` for a model that is told whether nothing was found or nothing could be read.

        So a read that fails raises :class:`MemoryManagerError`, whatever the backend is set to
        do with failed reads. Override it if :meth:`search` answers those with an empty list."""
        return self.search(query, top_k, user_id=user_id, agent_name=agent_name)

    def search_memories(
        self,
        query: str,
        memories: Sequence[MemoryName],
        top_k: int = 5,
        *,
        category: str | None = None,
        instance_readers: Mapping[str, Callable[[], dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        """Return the ``top_k`` best facts of all ``memories`` taken together.
        Summaries are not searched.

        A backend checks nobody's right to a memory. The only caller is the host's
        ``deerflow.agent_instances.memory_search.search_memories``, which does.

        Each result is a fact as :meth:`search` returns it, plus ``memory``: the
        entry of ``memories`` it was found under, the earliest where entries mean
        the same place. Facts of an instance have no ``source``. Ids are unique
        only within a memory, so do not merge facts by id. Read no other memory,
        record no use of a fact, and let the order of ``memories`` change nothing.

        ``instance_readers`` has, for every instance named, a call that returns its
        memory as :meth:`get_memory` does. It has to be made off the event loop.
        What it raises must reach the caller: an answer without one of the
        memories is not allowed. The host's readers also have ``to_rank()`` and
        ``found(rows)``, for a backend that ranks rows and needs only a few whole facts.

        A backend that takes names is given names that carry their present numbers and
        no readers: the host has admitted each instance's memory before the call.
        Default: unsupported (raise)."""
        raise NotImplementedError(f"search_memories not supported by {type(self).__name__}")

    # ── Memories by name (optional; a backend has both calls or neither) ──
    def bind(self, *, write: MemoryName | None, read: Sequence[MemoryName]) -> MemoryManager:
        """Return a manager for the memories named, without any input or output.

        ``read`` names at least one memory, each only once. An empty ``read``
        raises ``ValueError``, and a backend may raise it for a repeated one.
        On the returned manager:

        - ``add``, ``aadd`` and ``add_nowait`` go to ``write``, as do those of
          ``import_memory``, ``create_fact``, ``update_fact`` and
          ``delete_fact`` that the backend has. If that is ``None``, each one it
          has raises :class:`MemoryManagerError`, also where the
          backend is set to log and drop a write that fails.
        - ``get_context``, ``search``, ``get_memory`` and, where the backend has
          it, ``export_memory`` answer from all of ``read`` together, as do
          ``aget_context`` and ``asearch``.
        - ``user_id`` and ``agent_name`` choose nothing.
        - ``clear_memory``, ``delete_memory`` and ``reload_memory`` raise
          ``NotImplementedError``; clearing is :meth:`remove`. A backend's own
          form of one must not stay in reach here, where it would act by
          ``user_id``.
        - ``close``, ``shutdown_flush``, ``forget_thread``, ``cancel_by_agent``
          and ``warm`` raise :class:`MemoryManagerError`; they are asked of the
          backend itself.

        Refuse a kind of name you do not know, with ``ValueError``: there may
        be more kinds later.

        A bound manager is commonly of the same class and shares the backend's
        client, though nothing requires it. Default: ``NotImplementedError``."""
        raise NotImplementedError(f"bind not supported by {type(self).__name__}")

    def remove(self, names: Sequence[MemoryName]) -> None:
        """Delete everything kept under each of ``names``.

        Try every name, also after one failed, then raise :class:`MemoryNotRemoved`
        once with all that is left, whatever the backend's write policy. A name
        that holds nothing is a success, so asking twice does no harm.

        Refuse a kind of name you do not know: it counts as left, never as
        removed. Default: unsupported (raise)."""
        raise NotImplementedError(f"remove not supported by {type(self).__name__}")

    @classmethod
    def takes_names(cls) -> bool:
        """Whether this backend has :meth:`bind` and :meth:`remove`, told without building it."""
        return cls.bind is not MemoryManager.bind and cls.remove is not MemoryManager.remove

    def get_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        """Return the full memory document for the bucket. Default: unsupported.

        Raise ``MemoryReadError`` when it could not be read, whatever policy
        covers what a run reads: an empty document says that nothing is held.
        """
        raise NotImplementedError(f"get_memory not supported by {type(self).__name__}")

    def delete_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> None:
        """Delete the entire memory document for the bucket. Default: unsupported
        (dead contract -- zero callers)."""
        raise NotImplementedError(f"delete_memory not supported by {type(self).__name__}")

    def clear_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        """Clear the bucket's memory; return the cleared (now-empty) document.

        ``agent_name=None`` means all memory owned by the user. An explicit
        agent name clears only that agent's memory and must preserve shared
        user-level summaries. Default: unsupported (raise
        ``NotImplementedError``); backends that support clearing override.
        """
        raise NotImplementedError(f"clear_memory not supported by {type(self).__name__}")

    def forget_thread(self, thread_id: str) -> bool:
        """Drop buffered work from one deleted conversation. False while some of it is being written.

        Backends without a queue have nothing to drop.
        """
        return True

    def cancel_by_agent(
        self,
        agent_name: str | None = None,
        *,
        user_id: str | None = None,
    ) -> int:
        """Cancel buffered memory-extraction work for a scope.

        Backends without a debounce queue have nothing to cancel and inherit
        the default ``0``. DeerMem drops matching pending contexts so a deleted
        or cleared agent cannot be resurrected by a late timer fire.

        Scope (must stay symmetric with ``clear_memory`` / storage buckets):

        - ``user_id`` selects the user bucket. ``user_id=None`` means the
          **legacy no-user root only**, never "every user in the process".
        - ``agent_name=None`` cancels every agent bucket inside that user
          scope (including the default/global bucket).
        - An explicit ``agent_name`` cancels only that agent's pending
          contexts inside the same user scope.

        There is no "cancel the whole process-local queue" form of this
        method; callers that need a broader sweep must iterate known user
        scopes explicitly.

        Returns:
            Number of pending contexts cancelled. Default: ``0``.
        """
        return 0

    def settle_writes(self, *, user_id: str | None = None) -> None:
        """Return once every write that was under way in a user's memory has ended, in any process; raise if one does not end.

        The host calls it before it deletes a custom agent, whose folder can hold its memory.
        Backends that keep nothing there inherit this, which does nothing.
        """

    def import_memory(
        self,
        memory_data: dict[str, Any],
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        """Import a memory document into the bucket; return the merged result.

        An explicit ``agent_name`` replaces only that agent's facts. Shared
        user/history summaries must remain unchanged even when the incoming
        document contains summary fields. Default: unsupported.
        """
        raise NotImplementedError(f"import_memory not supported by {type(self).__name__}")

    def export_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        """Export the memory document for the bucket. Default: unsupported (dead
        contract -- zero callers; /memory/export routes via get_memory)."""
        raise NotImplementedError(f"export_memory not supported by {type(self).__name__}")

    def shutdown_flush(self, timeout: float) -> bool:
        """Best-effort bounded drain of pending updates on graceful shutdown.

        Runs on the Gateway shutdown path (after IM channels and the scheduler
        stop, so no new IM/scheduler updates arrive during the drain) to flush
        updates still sitting in the backend's debounce buffer. Without it, any
        update enqueued since the last timer fire is lost on restart / rolling
        deploy / SIGTERM, because the buffer is pure in-memory and the debounce
        worker is a daemon thread killed on process exit.

        Implementations must honour a *hard* ``timeout``: the drain makes a
        synchronous LLM call that cannot be interrupted, so the caller (the
        Gateway lifespan) needs a real upper bound that lines up with the K8s
        ``terminationGracePeriodSeconds`` (the drain must finish inside the pod
        grace window, or K8s SIGKILLs it mid-drain and the loss the drain is
        fixing is silently re-introduced).

        Returns ``True`` if the drain genuinely finished within ``timeout``
        (buffer empty, no worker still running, no exception); ``False`` on
        timeout or failure (the caller logs a warning and proceeds to exit --
        any unfinished tail is dropped, strictly better than no flush). Default:
        ``True`` (a backend with no buffer has nothing to drain), so the host may
        call this unconditionally when memory is enabled; backends with a debounce
        queue override to flush within ``timeout``.
        """
        return True

    # ── Tier 3: optional hooks ──────────────────────────────────────────
    # A-class: agent-side has real callers (startup warm-up, manual reload, fact
    # CRUD). Previously reached via ``hasattr`` probing; now contracted with
    # defaults so callers invoke directly and catch ``NotImplementedError``.
    # ``warm`` defaults to None (nothing to warm); the rest default to raise.
    def warm(self) -> bool | None:
        """Pre-warm backend resources at startup (e.g. the tiktoken encoding
        cache). Probed off the event loop by the Gateway lifespan.

        Return contract (tri-state so the host logs accurately):
          * ``True``  -- warmed successfully (or already cached / unnecessary).
          * ``False`` -- warming was attempted and failed (host falls back).
          * ``None``  -- this backend has nothing to warm (the default). The
            host logs a "skipping" message instead of the misleading "warmed
            successfully", so a non-DeerMem backend doesn't claim a tiktoken
            cache it never touched.

        Backends with heavy one-time init override and return ``True``/``False``.
        """
        return None

    def reload_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        """Drop the cached memory document and reload from storage. Default:
        unsupported (callers fall back to :meth:`get_memory`). Backends with a
        cache override."""
        raise NotImplementedError(f"reload_memory not supported by {type(self).__name__}")

    def create_fact(
        self,
        content: str,
        category: str = "context",
        confidence: float = 0.5,
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
    ) -> tuple[dict[str, Any], str | None]:
        """Manually add one fact. Returns ``(memory_data, fact_id)`` -- ``fact_id``
        is None when a storage cap evicted the just-added fact. Default: unsupported."""
        raise NotImplementedError(f"create_fact not supported by {type(self).__name__}")

    def delete_fact(
        self,
        fact_id: str,
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Delete one fact by id. Default: unsupported."""
        raise NotImplementedError(f"delete_fact not supported by {type(self).__name__}")

    def update_fact(
        self,
        fact_id: str,
        content: str | None = None,
        category: str | None = None,
        confidence: float | None = None,
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Update one fact by id (preserving omitted fields). Default: unsupported."""
        raise NotImplementedError(f"update_fact not supported by {type(self).__name__}")

    # One item, without the whole memory in the answer. A backend that stores items one
    # by one overrides these; any other does them with the operations above.
    # ``message`` is the reply a tool's call stands in, for a backend that keeps it.
    def add_item(
        self,
        content: str,
        category: str = "context",
        confidence: float = 0.5,
        *,
        message: str | None = None,
        agent_name: str | None = None,
        user_id: str | None = None,
    ) -> MemoryItemAnswer:
        """Add one item. Without room for it the answer has no item."""
        document, item_id = self.create_fact(content, category, confidence, agent_name=agent_name, user_id=user_id)
        return _answer(document, item_id)

    def change_item(
        self,
        item_id: str,
        content: str | None = None,
        category: str | None = None,
        confidence: float | None = None,
        *,
        revision: int | None = None,
        message: str | None = None,
        agent_name: str | None = None,
        user_id: str | None = None,
    ) -> MemoryItemAnswer:
        """Change one item, only while it has this *revision* if one is given.

        The answer can be another item: the one that had the new text already.
        ``KeyError``: there is no such item. ``MemoryConflictError``: it has changed.
        """
        self._require_revision(item_id, revision, agent_name=agent_name, user_id=user_id)
        return _answer(self.update_fact(item_id, content, category, confidence, agent_name=agent_name, user_id=user_id), item_id)

    def remove_item(
        self,
        item_id: str,
        *,
        revision: int | None = None,
        message: str | None = None,
        agent_name: str | None = None,
        user_id: str | None = None,
    ) -> MemoryItemAnswer:
        """Remove one item. Errors as in :meth:`change_item`."""
        self._require_revision(item_id, revision, agent_name=agent_name, user_id=user_id)
        return _answer(self.delete_fact(item_id, agent_name=agent_name, user_id=user_id), None)

    def read_item(
        self,
        item_id: str,
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        """One item as whoever this is bound for may see it; ``None`` if there is none."""
        return _answer(self.get_memory(agent_name=agent_name, user_id=user_id), item_id).item

    # ── Items a page at a time ──────────────────────────────────────────
    @property
    def shows_items(self) -> bool:
        """Whether :meth:`page`, :meth:`read_item` and the one-item calls give items with only what their reader may see."""
        return False

    def read_by(self, reader: MemoryReader) -> MemoryManager:
        """This memory for one reader, where :attr:`shows_items`. Unbound, it shows no more than a run may see."""
        return self

    @property
    def item_limit(self) -> int | None:
        """The most items one memory holds, where the backend has such a number."""
        return None

    def page(
        self,
        *,
        before: PageMark | None = None,
        search: str | None = None,
        limit: int = 100,
        agent_name: str | None = None,
        user_id: str | None = None,
    ) -> MemoryPage:
        """Up to *limit* items after *before*, the newest first; with *search*, those whose text holds it.

        Default: cut from the whole memory of :meth:`get_memory`.
        """
        document = self.get_memory(agent_name=agent_name, user_id=user_id)
        found = page_of(document.get("facts") or [], before=before, search=search, limit=limit)
        found.summary = summaries_of(document)
        found.limit = self.item_limit
        found.full = found.limit is not None and found.total >= found.limit
        return found

    def _require_revision(self, item_id: str, revision: int | None, **scope: str | None) -> None:
        if revision is None:
            return
        item = self.read_item(item_id, **scope)
        if item is None:
            raise KeyError(item_id)
        if item.get("revision", revision) != revision:
            raise MemoryConflictError("The item has changed")

    # B-class: no agent-side caller yet -- signatures only, for future scenarios.
    # Default no-op so callers can invoke unconditionally without gating. (The
    # self-serving hooks on_delegation / on_session_end / on_memory_write are
    # deliberately NOT contracted: no caller, no event source, or subsumed by
    # the callbacks field.)
    def on_pre_compress(self, messages: list[Any]) -> str:
        """Memory -> compressor feedback (future memory-driven summary
        enrichment). Returns text to inject into the compression prompt
        (default: none)."""
        return ""

    def on_turn_start(self, turn_number: int, message: Any, **kwargs: Any) -> None:
        """Turn-start nudge (future background review). Default: no-op."""
        return None

    def refresh_judge(self, judge: Any) -> None:
        """Replace the injected memory judge after a judging-config hot-reload.

        Called by :func:`get_memory_manager` when ``memory.prescreen`` or
        ``memory.signal_classification`` changes in ``config.yaml``, so toggling
        a mode takes effect without restarting the process. Default: no-op (a
        backend without a judge ignores it).
        """
        return None

    # ── Async (speculative) ──────────────────────────────────────────────
    # Interface placeholders so a future async LLM client can override without
    # changing the contract. Defaults delegate to the sync methods (no
    # concurrency benefit -- the real LLM call stays sync); callers today use
    # the sync path.
    async def aadd(
        self,
        thread_id: str,
        messages: list[Any],
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        return self.add(thread_id, messages, agent_name=agent_name, user_id=user_id, trace_id=trace_id)

    async def aget_context(
        self,
        user_id: str | None,
        *,
        agent_name: str | None = None,
        thread_id: str | None = None,
        query: str | None = None,
    ) -> str:
        return self.get_context(user_id, agent_name=agent_name, thread_id=thread_id, **context_query_kwargs(self.get_context, query))

    async def asearch(
        self,
        query: str,
        top_k: int = 5,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.search(query, top_k, user_id=user_id, agent_name=agent_name, category=category)

    # ── Construction ─────────────────────────────────────────────────────
    @classmethod
    @abstractmethod
    def from_config(
        cls,
        backend_config: dict[str, Any],
        *,
        mode: Literal["middleware", "tool"] = "middleware",
        **host_hooks: Any,
    ) -> MemoryManager:
        """Build a fully-wired instance from backend config + host-provided hooks.

        The factory calls this instead of constructing the class directly, so
        each backend owns its own assembly (parse config, wire dependencies,
        consume the host hooks it needs). Adding a backend = implement
        ``from_config``; the factory stays unchanged. ``host_hooks`` carries
        host-provided callables/values (tracing, hidden-message filter,
        trace-context manager, a host-llm factory); a backend that needs none
        of them (e.g. noop) ignores them and returns
        ``cls(backend_config=backend_config, mode=mode)``.
        """

    def close(self) -> None:
        """Release backend resources during graceful process shutdown.

        Backends that own external resources may override this hook. The
        default is intentionally a no-op for lightweight or third-party
        implementations.
        """
        return None


# ── Backend discovery (drop-in) ───────────────────────────────────────────
def _scan_backends() -> dict[str, type[MemoryManager]]:
    """Discover pluggable backends under ``backends/<name>/``.

    Each subpackage that exposes a ``MANAGER_CLASS`` attribute (a
    :class:`MemoryManager` subclass) is registered under its folder name.
    Results are cached for the process. Folder name == backend name ==
    ``manager_class`` config value (drop-in contract). A backend that fails
    to import is logged and skipped so a broken optional backend never breaks
    the factory.
    """
    global _backends_cache
    if _backends_cache is not None:
        return _backends_cache

    registry: dict[str, type[MemoryManager]] = {}
    if not _BACKENDS_DIR.is_dir():
        _backends_cache = registry
        return registry

    for entry in sorted(_BACKENDS_DIR.iterdir()):
        if not entry.is_dir() or entry.name.startswith(("_", ".")):
            continue
        if not (entry / "__init__.py").is_file():
            continue
        dotted = f"deerflow.agents.memory.backends.{entry.name}"
        try:
            module: ModuleType = importlib.import_module(dotted)
        except Exception:  # noqa: BLE001 - a broken backend must not break the factory
            logger.exception("Failed to import memory backend %r; skipping", entry.name)
            continue
        cls = getattr(module, _MANAGER_CLASS_ATTR, None)
        if cls is None:
            continue
        if not (isinstance(cls, type) and issubclass(cls, MemoryManager)):
            logger.warning(
                "Memory backend %r exposes MANAGER_CLASS=%r which is not a MemoryManager subclass; skipping",
                entry.name,
                cls,
            )
            continue
        registry[entry.name] = cls

    _backends_cache = registry
    return registry


def _resolve_manager_class(manager_class: str, *, allow_discovery: bool = True) -> type[MemoryManager]:
    """Resolve a ``manager_class`` config value to a concrete class.

    Resolution order:
      1. Registered short name (from :func:`_scan_backends`).
      2. Dotted import path (``pkg.mod:Cls`` or ``pkg.mod.Cls``).

    A value that resolves to neither is a config error: raise rather than
    silently fall back to a different storage backend. Memory is persistent
    state, so silently substituting DeerMem when an explicit ``manager_class``
    fails to resolve (typo / import error / missing attr) would route writes to
    the wrong store -- a silent data-integrity footgun. Fail loud (the manager
    is resolved eagerly at startup so it can be warmed) so the operator fixes
    ``memory.manager_class`` instead of discovering the mismatch later.
    """
    # Timeout preparation may only inspect already-loaded backends. Do not
    # turn a cold registry or dotted import into event-loop file/import I/O.
    registry = _scan_backends() if allow_discovery else (_backends_cache or {})
    if manager_class in registry:
        return registry[manager_class]

    # Treat as a dotted path: support both "pkg.mod:Cls" and "pkg.mod.Cls".
    dotted_error: str | None = None
    if ":" in manager_class:
        module_path, _, attr = manager_class.partition(":")
    else:
        module_path, _, attr = manager_class.rpartition(".")
    if module_path and attr:
        try:
            module = importlib.import_module(module_path) if allow_discovery else sys.modules.get(module_path)
        except ImportError as e:
            dotted_error = f"cannot import module {module_path!r}: {e}"
        else:
            if allow_discovery:
                cls = getattr(module, attr, None)
            else:
                cls = vars(module).get(attr) if module is not None else None
            if cls is None:
                dotted_error = f"attribute {attr!r} not found in {module_path!r}"
            elif not (isinstance(cls, type) and issubclass(cls, MemoryManager)):
                dotted_error = f"{manager_class!r} resolved to non-MemoryManager {cls!r}"
            else:
                return cls

    raise ValueError(
        f"memory.manager_class={manager_class!r} is not a registered backend name "
        f"(known: {sorted(registry)}) nor a resolvable 'pkg.mod:Cls' path" + (f": {dotted_error}" if dotted_error else "") + ". Fix memory.manager_class in config; refusing to silently fall back to a "
        "different storage backend (memory is persistent state -- a wrong store is a "
        "silent data-integrity footgun)."
    )


def backend_requires_passive_writes_in_tool_mode(manager_class: str) -> bool:
    """Return whether a backend needs middleware writes in tool mode.

    Resolve the class without constructing it so agent assembly does not run
    backend startup checks or perform network I/O.
    """
    return _resolve_manager_class(manager_class).requires_passive_writes_in_tool_mode


def backend_can_look_up(manager_class: str) -> bool:
    """Whether a run in the usual mode can search what this backend keeps: it searches several memories. Builds nothing.

    A backend that cannot be found is said by whoever uses it.
    """
    try:
        found = _resolve_manager_class(manager_class)
    except Exception:  # noqa: BLE001
        return False
    return found.supports_search and found.search_memories is not MemoryManager.search_memories


# ── Host-default hook providers (passed to from_config by the factory) ────
#
# These callables are the host's defaults for the slots a backend may consume
# (tracing, hidden-message filtering, trace-context binding, a host default
# LLM). The portable backend package never names a deer-flow concept; the host
# supplies them HERE (host code outside ``backends/deermem/``). The factory
# passes them to ``cls.from_config(..., **host_hooks)``; each backend's
# ``from_config`` consumes the ones it needs (DeerMem does; noop ignores them).
# An explicit value in ``backend_config`` (set programmatically) takes
# precedence and is left untouched (from_config's merge skips present keys).
#
# Imports are lazy (matching the ``runtime_home`` precedent) so this module
# stays cheap to import and so another agent vendoring the contract only has
# to edit these helpers, not the top-level imports.
class LangfuseMemoryCallbacks(MemoryCallbacks):
    """Host default callbacks: trace the memory LLM call at its boundary.

    Implements ``on_memory_llm_call`` (pre-LLM-call) by merging langfuse trace
    metadata into ``invoke_config`` -- identical to the former
    ``_host_default_tracing_callback`` (same signature, same timing, same
    mutation), repackaged as a callbacks method so the langfuse binding lives in
    host code and the portable backend package never names langfuse. No-op when
    langfuse is not an enabled tracing provider. A model the backend built
    itself also gets the host's tracing callbacks for the call: without them,
    LangSmith would be sent to by LangChain's own tracer, error texts uncleaned.
    """

    def __init__(self, *, extensions=None) -> None:
        if extensions is None:
            from deerflow.extensions import get_loaded_extensions

            extensions = get_loaded_extensions()
        self._extensions = extensions

    def on_memory_llm_call(
        self,
        invoke_config: dict[str, Any],
        *,
        thread_id: str | None,
        user_id: str | None,
        trace_id: str | None,
        model_name: str | None,
    ) -> None:
        from deerflow.tracing import build_tracing_callbacks, inject_langfuse_metadata

        # No name: the host's default model answers, which carries them already.
        if model_name and (callbacks := build_tracing_callbacks()):
            invoke_config["callbacks"] = callbacks
        inject_langfuse_metadata(
            invoke_config,
            thread_id=thread_id,
            user_id=user_id,
            assistant_id="memory_agent",
            model_name=model_name,
            environment=os.environ.get("DEER_FLOW_ENV") or os.environ.get("ENVIRONMENT"),
            deerflow_trace_id=trace_id,
        )

    def on_memory_llm_result(
        self,
        invoke_config: dict[str, Any],
        *,
        prompt: Any,
        response: Any,
        error: BaseException | None,
        duration_ms: float,
        model_name: str | None,
    ) -> None:
        """Forward a DeerMem provider result using the captured snapshot."""
        extensions = self._extensions
        if not extensions.has_system_model_observers:
            return
        try:
            from deerflow_extension_api import (
                SystemModelRequest,
                SystemModelResult,
                SystemOperationKind,
            )

            from deerflow.extensions.notify import (
                dispatch_system_model_observation,
                notify_system_model_call,
                task_store_for_system_call,
            )

            dispatch_system_model_observation(
                notify_system_model_call(
                    extensions,
                    task_store_for_system_call(invoke_config),
                    SystemOperationKind.MEMORY,
                    SystemModelRequest(
                        messages=prompt,
                        model_name=model_name,
                        invoke_config=invoke_config,
                    ),
                    SystemModelResult(
                        response=response,
                        error=error,
                        duration_ms=duration_ms,
                    ),
                ),
                SystemOperationKind.MEMORY.value,
            )
        except Exception:
            # Only the bridge's own failures are non-fatal. A teardown signal
            # must propagate, matching the boundary the DeerMem-side call
            # site documents and tests.
            logger.warning(
                "Extension observation of the memory model call failed (non-fatal)",
                exc_info=True,
            )


def _host_default_should_keep_hidden_message(additional_kwargs: Any) -> bool:
    """deer-flow default for DeerMem's ``should_keep_hidden_message`` slot.

    Keep a ``hide_from_ui`` message only when it carries a human-input
    clarification response, so the user's clarification is captured into
    memory; drop all other hidden messages (framework-internal reminders,
    view-image payloads, etc.). Restores the pre-abstraction behaviour where
    ``message_processing`` imported ``read_human_input_response`` directly.
    """
    from deerflow.agents.human_input import read_human_input_response

    return read_human_input_response(additional_kwargs) is not None


def _host_default_llm() -> Any:
    """deer-flow default for DeerMem's ``host_llm`` slot (zero-config extraction).

    Builds the host's default chat model (``create_chat_model(name=None)`` ->
    app default, ``attach_tracing=True`` so memory LLM calls surface in langfuse
    via the callbacks' ``on_memory_llm_call`` metadata merge), mirroring pre-abstraction
    ``model_name: null``. Returns ``None`` if no model is available (no models
    configured) so DeerMem no-ops extraction with a clear error rather than
    crashing startup.

    DeerMem keeps what this returns for the life of the process, so it is the
    default model as the configuration gives it at each call
    (``_DefaultModel``): a key that a state keeps from being asked after the
    memory started is not asked by it either, and is asked again once the
    state ends.
    """
    try:
        from deerflow.models import create_chat_model

        first = create_chat_model(name=None)
    except Exception:  # noqa: BLE001 - no default model is a config state, not a crash
        logger.warning("Could not build host default model for DeerMem memory extraction; memory extraction will be disabled", exc_info=True)
        return None
    return _DefaultModel(first)


class _DefaultModel:
    """The host's default chat model, built again whenever the configuration it came from is replaced.

    ``get_app_config()`` returns a new configuration for every change of the
    company's keys or of the states held, so each call uses the entries in
    force then; a call while a state lasts raises ``ModelUnanswered`` and
    sends nothing.
    """

    def __init__(self, first: Any) -> None:
        from deerflow.config.app_config import get_app_config

        self._built = (get_app_config(), first)

    def _model(self) -> Any:
        from deerflow.config.app_config import get_app_config
        from deerflow.models import create_chat_model

        config = get_app_config()
        built = self._built
        if built[0] is not config:
            built = self._built = (config, create_chat_model(name=None, app_config=config))
        return built[1]

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        return self._model().invoke(*args, **kwargs)

    async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
        return await self._model().ainvoke(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._model(), name)


def _host_default_extraction_callback(payload: Any) -> None:
    """deer-flow default for DeerMem's ``extraction_callback`` slot.

    Logs post-extraction metrics (token usage, facts passing/rejected by the
    confidence filter, gate rejection rate) for ops observability, and flags a
    high rejection rate
    (>60%) so a prompt/threshold regression is visible without inspecting every
    trace. A Langfuse-aware callback can replace this to emit a dedicated
    extraction span; the metrics keys are stable for that handoff. Exceptions
    are never raised (the DeerMem side already wraps the call).
    """
    if not isinstance(payload, dict):
        return
    extracted = payload.get("facts_extracted")
    passed_confidence = payload.get("facts_passed_confidence")
    rejected = payload.get("rejected_low_confidence", 0)
    rejected_by_scope = payload.get("rejected_by_scope_gate", 0)
    scope_breakdown = payload.get("scope_gate_rejections")
    thread_id = payload.get("thread_id")
    model_name = payload.get("model_name")
    if isinstance(extracted, int) and isinstance(passed_confidence, int) and extracted > 0:
        rejection_rate = (extracted - passed_confidence) / extracted
        logger.info(
            "Memory extraction metrics: thread=%s model=%s extracted=%d passed_confidence=%d rejected=%d rejection_rate=%.2f",
            thread_id,
            model_name,
            extracted,
            passed_confidence,
            rejected,
            rejection_rate,
        )
        if rejection_rate > 0.6:
            logger.warning(
                "Memory extraction rejection rate %.0f%% exceeds 60%% - review extraction prompt / confidence threshold (thread=%s)",
                rejection_rate * 100,
                thread_id,
            )
    else:
        logger.info(
            "Memory extraction metrics: thread=%s model=%s success=%s token_usage=%s",
            thread_id,
            model_name,
            payload.get("success"),
            payload.get("token_usage"),
        )
    if isinstance(scope_breakdown, dict):
        logger.info(
            "Memory scope-gate metrics: thread=%s model=%s rejected=%s breakdown=%s",
            thread_id,
            model_name,
            rejected_by_scope,
            scope_breakdown,
        )
        fact_breakdown = scope_breakdown.get("facts")
        fact_scope_rejected = sum(value for value in fact_breakdown.values() if isinstance(value, int)) if isinstance(fact_breakdown, dict) else 0
        if isinstance(extracted, int) and extracted > 0 and fact_scope_rejected / extracted > 0.6:
            logger.warning(
                "Memory fact scope-gate rejection rate %.0f%% exceeds 60%% - review extraction model classification / prompt (thread=%s)",
                fact_scope_rejected / extracted * 100,
                thread_id,
            )
    prescreen = payload.get("prescreen")
    if isinstance(prescreen, dict):
        # Keep the original verdict visible even when the destination requires extraction.
        logger.info(
            "Memory pre-screen: thread=%s mode=%s verdict=%s p=%s cached=%s digest=%s fallback=%s%s",
            thread_id,
            prescreen.get("mode"),
            prescreen.get("verdict"),
            prescreen.get("probability"),
            prescreen.get("cached"),
            prescreen.get("digest"),
            prescreen.get("fallback_reason"),
            " synth_memory_always_extract=True" if payload.get("synth_memory_always_extract") is True else "",
        )
    signal_classification = payload.get("signal_classification")
    if isinstance(signal_classification, dict):
        logger.info(
            "Memory signal classification: thread=%s mode=%s labels=%s cached=%s digest=%s fallback=%s",
            thread_id,
            signal_classification.get("mode"),
            signal_classification.get("labels"),
            signal_classification.get("cached"),
            signal_classification.get("digest"),
            signal_classification.get("fallback_reason"),
        )
    if payload.get("skip_vetoed_by_model_signal"):
        logger.info("Memory pre-screen skip vetoed by a model signal (thread=%s)", thread_id)


def _host_may_write(user_id: str | None) -> bool:
    """False once this account was deleted, also in a process that was never told.

    A deleted account never comes back: whoever signs in that way again has another
    id, so what was taken for the old one can't be written for the new one. Somebody
    without a row, as where nobody signs in, can't be deleted.
    """
    from sqlalchemy import select

    from deerflow.persistence.engine import get_session_factory, run_on_engine_loop
    from deerflow.persistence.user.model import UserRow

    sf = get_session_factory()
    if user_id is None or sf is None:
        return True

    async def ask() -> bool:
        async with sf() as session:
            return await session.scalar(select(UserRow.released_at).where(UserRow.id == user_id)) is None

    return run_on_engine_loop(ask, timeout=_MAY_WRITE_SECONDS)


def _collect_host_hooks() -> dict[str, Any]:
    """Provide host hook callables for backends to consume in ``from_config``.

    The factory is a hook *provider*; each backend's ``from_config`` is the
    *consumer* that decides which hooks to use (so adding a backend does not
    change this factory). ``host_llm`` is provided as a factory callable
    (``host_llm_factory``) rather than a built instance so a backend only
    builds the host default model when it actually needs one (i.e. has no model
    of its own) -- building an unused default on every startup would waste
    time. The others are direct values (cheap function refs).

    ``judge`` is built here from the host memory config (pre-screening and signal
    classification) and is ``None`` when both sides are off, which leaves the
    extraction path byte-identical to a deployment without the feature. A
    configured-but-unusable judge fails *here* (agent build time) rather than
    silently degrading on the first batch: it can decide whether a call happens,
    so a half-configured one must not run.
    """
    from deerflow.agents.memory.clearings import still_to_learn
    from deerflow.agents.memory.database_storage import live_embedding_settings
    from deerflow.agents.memory.read_lifetime import current
    from deerflow.config.app_config import submitting_memory_question
    from deerflow.projects.memory import prepare_project_extraction
    from deerflow.projects.rule_proposals import merge_project_captures
    from deerflow.trace_context import ensure_trace_context

    def scoped_project_extraction(messages, thread_id, user_id):
        if current_memory_execution() is not None:
            return None
        return prepare_project_extraction(messages, thread_id, user_id)

    return {
        "embedding_settings": live_embedding_settings,
        "embedding_lifetime": current,
        "embedding_submission": submitting_memory_question,
        "project_memory": scoped_project_extraction,
        "merge_queue_messages": merge_project_captures,
        "may_write": _host_may_write,
        "still_to_learn": still_to_learn,
        "callbacks": LangfuseMemoryCallbacks(),
        "should_keep_hidden_message": _host_default_should_keep_hidden_message,
        "trace_context_manager": ensure_trace_context,
        "host_llm_factory": _host_default_llm,
        "extraction_callback": _host_default_extraction_callback,
        "judge": _host_default_judge(),
    }


def _host_default_judge() -> Any:
    """Build the memory judge from the host memory config (``None`` when every side is off)."""
    from deerflow.agents.memory.signals.coordinator import build_memory_judge

    return build_memory_judge()


def _judging_config_signature(cfg: Any) -> str:
    """Stable signature of the host judging config, for change detection.

    Covers both slots in full (mode, ``use``, and provider ``config``), the
    shared top-level ``typesafe:`` block, and each enabled side's *resolved*
    connection identity. A side that does not override a connection field
    (endpoint, model, credential, deadlines) inherits it from that block, so
    editing the block must invalidate the cached judge; the resolved identity
    also catches a credential rotated through its environment variable, which
    the block's own fields do not show.
    """
    from deerflow.typesafe.connection import typesafe_defaults

    return json.dumps(
        {
            "prescreen": cfg.prescreen.model_dump(mode="json"),
            "signal_classification": cfg.signal_classification.model_dump(mode="json"),
            "typesafe": typesafe_defaults(),
            "effective_connections": _effective_connection_signature(cfg),
        },
        sort_keys=True,
    )


def _effective_connection_signature(cfg: Any) -> dict[str, Any]:
    """Each judging side's resolved connection identity, keyed by slot.

    Uses the same ``resolve_connection_for_mode`` the providers use, so the
    signature reflects the *effective* settings (slot override > shared block >
    built-in defaults > environment credential) rather than config text alone.
    It records the credential's fingerprint, never the key. A side that is off
    resolves to ``None``; a side whose config cannot resolve is marked
    ``unresolved`` instead of raising, so this signature can never break
    ``get_memory_manager()`` — the rebuild that follows surfaces the same error.
    """
    from deerflow.agents.memory.prescreen.contract import CONFIGURATION_SOURCE as PRESCREEN_SOURCE
    from deerflow.agents.memory.signals.contract import CONFIGURATION_SOURCE as SIGNAL_SOURCE
    from deerflow.typesafe.connection import resolve_connection_for_mode, typesafe_defaults

    defaults = typesafe_defaults()
    signature: dict[str, Any] = {}
    for name, slot, source in (
        ("prescreen", cfg.prescreen, PRESCREEN_SOURCE),
        ("signal_classification", cfg.signal_classification, SIGNAL_SOURCE),
    ):
        try:
            connection = resolve_connection_for_mode(mode=slot.mode, settings=slot.config, defaults=defaults, configuration_source=source)
        except Exception:
            signature[name] = {"unresolved": True}
            continue
        signature[name] = None if connection is None else {**connection.public_parameters(), "credential": connection.credential_fingerprint()}
    return signature


def _refresh_judge_for_reloaded_config(manager: MemoryManager) -> None:
    """Rebuild and re-inject the judge when the host judging config changed.

    The manager singleton (and its judge) is built once, yet ``memory.*`` is
    documented as hot-reloadable and a mode toggle must take effect:
    ``enforce`` -> ``off`` must stop skipping extraction and sending the
    conversation to the provider, and ``off`` -> ``shadow`` must start
    recording. Rebuild here so storage / queue / LLM dependencies stay intact
    and only the judging hook is swapped.
    """
    global _memory_judge_signature
    signature = _judging_config_signature(get_memory_config())
    if signature == _memory_judge_signature:
        return
    try:
        judge = _host_default_judge()
    except Exception:
        # A transiently broken judging config must not fail every memory call.
        # Keep the last-good judge, record the signature so the rebuild is not
        # retried until the config is edited again, and surface it loudly.
        logger.error("Failed to rebuild the memory judge from the reloaded config; keeping the previous judge", exc_info=True)
        with _manager_lock:
            _memory_judge_signature = signature
        return
    # Publish under the manager lock, revalidating the config generation first:
    # another thread may have rolled the config back (e.g. enforce -> off) while
    # this judge was being built, and installing it then would resurrect the
    # superseded mode for already-queued batches. If the generation moved, drop
    # this build and let the next lookup rebuild for the current config.
    with _manager_lock:
        if _judging_config_signature(get_memory_config()) != signature:
            return
        manager.refresh_judge(judge)
        _memory_judge_signature = signature
    logger.info("Memory judge refreshed after a memory judging-config change")


def resolve_deermem_storage_path(backend_config: Mapping[str, Any]) -> str:
    """Return the absolute DeerMem data root the host injects for ``backend_config``.

    Zero-config UX: an empty ``storage_path`` is deer-flow's state dir (absolute,
    CWD-independent), so memory lands at ``{runtime_home}/users/{user_id}/memory.json``
    (deer-flow's base_dir, same as pre-abstraction). A relative value is resolved
    against ``runtime_home()`` to preserve those semantics; left as-is it would be
    CWD-relative and fragile. Resolved in host code so the portable ``paths.py``
    stays free of any runtime_home dependency. The Gateway startup gate reuses it
    to locate the derived retrieval index without constructing a backend.
    """
    from deerflow.config.runtime_paths import runtime_home

    storage_path = str(backend_config.get("storage_path") or "")
    if not storage_path:
        return str(runtime_home())
    if not Path(storage_path).is_absolute():
        return str((Path(runtime_home()) / storage_path).resolve())
    return storage_path


# ── Singleton factory ─────────────────────────────────────────────────────
def _ends_a_run(error: Exception) -> bool:
    """Whether a run can fail for *error*. Such a failed build is not kept: it would fail every run that follows."""
    return isinstance(error, OSError | SQLAlchemyError | MemoryManagerError)


def _as_before(kind: type[Exception]) -> Exception:
    """A new error for a build that failed a moment ago, of its class where that can be made from a text."""
    text = "The memory backend could not be built a moment ago"
    try:
        return kind(text)
    except Exception:  # noqa: BLE001 -- its class wants more than a text
        return RuntimeError(f"{text} ({kind.__name__})")


def _get_host_memory_manager() -> MemoryManager:
    """Return the singleton :class:`MemoryManager` for the active config.

    Reads ``MemoryConfig.manager_class`` and resolves it via
    :func:`_resolve_manager_class`. The instance is cached; call
    :func:`reset_memory_manager` to force re-resolution (tests / runtime
    backend switching).
    """
    global _memory_manager, _memory_judge_signature, _failed_build
    if _memory_manager is not None:
        # The manager is built once; refresh only the judge so a hot-reloaded
        # memory.prescreen / memory.signal_classification takes effect (a mode
        # switch must not keep a stale judge deciding or a stale skip persisting).
        _refresh_judge_for_reloaded_config(_memory_manager)
        return _memory_manager

    # deer-flow is multi-threaded: memory injection runs via asyncio.to_thread,
    # the update queue fires on a Timer thread, and gateway/agent threads all
    # reach here. Double-checked locking ensures only one instance is built even
    # on first-call contention -- essential since backends now own stateful
    # dependencies (DeerMem owns its storage/queue/updater; others may open
    # connections) constructed here in __init__.
    with _manager_lock:
        if _memory_manager is not None:
            # Another thread built the singleton while we waited for the lock; it
            # installed the matching judge signature, and the lock-free fast path
            # above is what handles later config edits. (Refreshing here would
            # re-enter _manager_lock.)
            return _memory_manager

        cfg = get_memory_config()
        manager_class = cfg.manager_class
        settings = (manager_class, cfg.mode, dict(cfg.backend_config or {}))
        if _failed_build is not None:
            failed_at, tried, kind = _failed_build
            if tried == settings and time.monotonic() - failed_at < _BUILD_RETRY_SECONDS:
                raise _as_before(kind)
        cls = _resolve_manager_class(manager_class)
        backend_config = dict(cfg.backend_config or {})
        backend_config["storage_path"] = resolve_deermem_storage_path(backend_config)
        # storage_path-is-a-file guard lives on DeerMemConfig.model_validator
        # now (DeerMem-private semantics; fires even when the factory bypassed).
        # Host hook providers: the factory supplies these as kwargs; each
        # backend's from_config decides which to consume (the factory stays
        # backend-agnostic -- it no longer knows which hooks a backend needs).
        # An explicit value in backend_config still wins (from_config's merge
        # skips keys already present).
        from deerflow.agents.memory.database_storage import storage_hook

        host_hooks = _collect_host_hooks() | storage_hook(cfg)
        # ``mode`` mirrors host MemoryConfig.mode so the invariant validator
        # (mode=="tool" requires search) can fire on the factory path too.
        try:
            _memory_manager = cls.from_config(backend_config, mode=cfg.mode, **host_hooks)
        except Exception as error:
            if not _ends_a_run(error):
                _failed_build = (time.monotonic(), settings, type(error))
            raise
        _failed_build = None
        _memory_judge_signature = _judging_config_signature(cfg)
        logger.info("Memory manager resolved: %s (manager_class=%r)", cls.__name__, manager_class)
        return _memory_manager


def forget_waiting_updates(thread_id: str) -> bool:
    """``forget_thread`` of this process's manager, without making one.

    A synth's memory has queues of its own. They need nothing here: each write is
    admitted again and refused once the conversation has no row.
    """
    with _manager_lock:
        manager = _memory_manager
    return manager is None or manager.forget_thread(thread_id)


def finish_pending_memory() -> bool:
    """Drain this process's existing backend on terminal exit, without starting a new one."""
    manager = _memory_manager
    return manager is None or manager.shutdown_flush(get_memory_config().shutdown_flush_timeout_seconds)


def built_manager_class() -> type[MemoryManager] | None:
    """The class of the installation's backend, ``None`` until it is built. Builds and reads nothing, so it can be asked on the event loop."""
    return None if _memory_manager is None else type(_memory_manager)


def get_memory_manager() -> MemoryManager:
    execution = _instance_execution.get()
    if execution is not None:
        from deerflow.agent_instances.memory import get_instance_memory_manager

        return get_instance_memory_manager(execution, _get_host_memory_manager)
    return _get_host_memory_manager()


def memory_read_failures_are_fatal(
    manager_class: str,
    backend_config: dict[str, Any] | None,
    *,
    resolved_only: bool = False,
) -> bool | None:
    """Resolve strict-read capability without constructing a new manager.

    With ``resolved_only``, never scan/import backends; return ``None`` when
    the class is not already loaded. The caller can finish discovery inside
    its bounded worker. Invalid config and full-resolution failures fail closed.
    """

    try:
        cls = _resolve_manager_class(manager_class, allow_discovery=not resolved_only)
    except Exception:
        if resolved_only:
            return None
        logger.exception("Could not resolve memory read failure policy; treating the read timeout as fatal")
        return True
    try:
        return cls.read_failures_are_fatal_for_config(backend_config)
    except Exception:
        logger.exception("Could not resolve memory read failure policy; treating the read timeout as fatal")
        return True


def reset_memory_manager() -> None:
    """Clear the cached singleton manager and the backend registry.

    The next :func:`get_memory_manager` call re-reads the config and re-scans
    backends. Use this in tests or when switching backends at runtime.
    """
    global _memory_manager, _backends_cache, _memory_judge_signature, _failed_build
    with _manager_lock:
        _failed_build = None
        _memory_manager = None
        _backends_cache = None
        _memory_judge_signature = None
