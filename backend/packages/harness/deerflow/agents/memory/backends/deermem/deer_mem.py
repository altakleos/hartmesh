"""DeerMem -- the default :class:`MemoryManager` backend (self-contained).

DeerMem wraps the DeerFlow memory machinery (the five ``core/`` modules:
storage / queue / updater / prompt / message_processing) behind the
backend-neutral :class:`~deerflow.agents.memory.manager.MemoryManager`
contract. DeerMem owns its storage / queue / updater as ``PrivateAttr`` dependencies
(no module-level singletons): the factory passes ``backend_config`` to the
BaseModel field, and ``model_post_init`` parses it into a :class:`DeerMemConfig`
and constructs the dependencies. Behaviour matches the pre-abstraction code: the same filter +
human/ai validation + correction/reinforcement detection feeds the same
debounced queue; the same ``format_memory_for_injection`` produces injection
text; the same CRUD backs the management endpoints.

DeerMem-private concerns (filter/detect, the ``<memory>`` wrap, ``enabled``
gating, the facts model) deliberately stay OUT of the ABC -- they live here.
``warm`` / ``reload_memory`` / fact CRUD are tier-3 optional hooks ON the ABC
(with defaults: ``warm``=True, the rest raise ``NotImplementedError``); DeerMem
overrides the ones it supports. Callers (gateway / client / tools) invoke them
directly and catch ``NotImplementedError`` for unsupported backends -- no more
``hasattr`` probing.
"""

from __future__ import annotations

import copy
import logging
import threading
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import Any, ClassVar, Literal, NamedTuple

from pydantic import ConfigDict, PrivateAttr

from deerflow.agents.memory.manager import InstanceMemoryName, MemoryConflictError, MemoryCorruptionError, MemoryDuplicateFactIdError, MemoryItemAnswer, MemoryManager, MemoryName, PersonMemoryName

from .deermem.config import DeerMemConfig
from .deermem.core import mixed
from .deermem.core.choose import Note, Room, _question, choose, note_of, own_and_persons, own_first, rank_by_words, readable, search_items, with_merged, word_order
from .deermem.core.eviction import EVICTION_POLICY_HYBRID_V1
from .deermem.core.llm import build_llm
from .deermem.core.message_processing import (
    SIGNAL_NAMES,
    detect_signals,
    filter_messages_for_memory,
    load_patterns,
    what_teaches,
)
from .deermem.core.paths import DEFAULT_AGENT_BUCKET
from .deermem.core.prompt import _count_tokens, format_memory_for_injection, load_prompt, load_prompt_messages, warm_tiktoken_cache
from .deermem.core.queue import MemoryUpdateQueue, QueueFull
from .deermem.core.relevance import build_idf, order_facts_for_query, rank_items, rank_matching_facts, tokenize, warm_tokenizer
from .deermem.core.storage import MemoryRevisionConflict, MemoryStorage, MemoryStorageCorruption, after_storing, create_storage
from .deermem.core.updater import DuplicateFactIdError, MemoryUpdater, _coerce_source_confidence

logger = logging.getLogger(__name__)


def _resolve_agent_name(agent_name: str | None) -> str:
    """Return DeerFlow's case-insensitive canonical agent identifier."""
    return agent_name.lower() if agent_name is not None else DEFAULT_AGENT_BUCKET


def _memory_key(name: MemoryName) -> tuple[Any, ...]:
    """Where DeerMem keeps the memory a name stands for, in the order memories are read.

    Two names with one key are one memory. The main chat's bucket sorts before
    ``lead-agent``, as it must: reading it moves in what an earlier layout kept
    there, which must not have been read from there before.
    """
    if isinstance(name, PersonMemoryName):
        return ("person", name.user_id, _resolve_agent_name(name.agent_name))
    if isinstance(name, InstanceMemoryName):
        return ("instance", name.instance_id)
    # A host with the older two-name contract has no third member of this union.
    if isinstance(name, MemoryName):
        return ("person with instance", name.user_id, name.instance_id)
    raise TypeError("A memory is named by PersonMemoryName, InstanceMemoryName or PersonInstanceMemoryName")


class _Fact(NamedTuple):
    """A fact of one of several memories, for ``rank_items``."""

    key: tuple[Any, ...]
    text: str
    confidence: Any
    words: str | None
    cutter: str | None
    memory: MemoryName
    row: Any
    #: Makes facts of rows; the one fact itself where the memory came as a document.
    found: Callable[[Sequence[Any]], list[dict[str, Any]]]

    @property
    def vector(self):
        return self.row.vector


def _call_backend(operation):
    """Translate DeerMem-private errors into the public manager contract."""
    try:
        return operation()
    except MemoryRevisionConflict as exc:
        raise MemoryConflictError(str(exc)) from exc
    except MemoryStorageCorruption as exc:
        error = MemoryCorruptionError(str(exc))
        error.nothing_stored = getattr(exc, "nothing_stored", True)
        raise error from exc
    except DuplicateFactIdError as exc:
        raise MemoryDuplicateFactIdError(str(exc)) from exc


def _legacy_source_value(source: Any) -> str:
    """Project structured source metadata back to the legacy public string."""
    if isinstance(source, str):
        return source
    if not isinstance(source, dict):
        return "unknown"
    source_type = source.get("type")
    thread_id = source.get("threadId")
    if source_type == "conversation" and isinstance(thread_id, str) and thread_id:
        return thread_id
    if isinstance(source_type, str) and source_type:
        return source_type
    if isinstance(thread_id, str) and thread_id:
        return thread_id
    return "unknown"


def _compat_document(memory_data: dict[str, Any]) -> dict[str, Any]:
    """Return the historical Manager/API shape without changing persistence."""
    result = copy.deepcopy(memory_data)
    for fact in result.get("facts", []):
        if isinstance(fact, dict):
            fact["source"] = _legacy_source_value(fact.get("source"))
    return result


class DeerMem(MemoryManager):
    """Default memory backend: file-backed facts + debounced LLM extraction."""

    # model_post_init raises nested settings errors through this model too.
    model_config = ConfigDict(hide_input_in_errors=True)

    # Backend-private dependencies are PrivateAttr (not pydantic fields): they
    # are non-pydantic objects (storage / llm / queue) that must NOT participate
    # in validation / serialization. Built once in model_post_init from
    # self.backend_config -> DeerMemConfig.
    _config: Any = PrivateAttr(default=None)
    _storage: Any = PrivateAttr(default=None)
    _llm: Any = PrivateAttr(default=None)
    _updater: Any = PrivateAttr(default=None)
    _queue: Any = PrivateAttr(default=None)
    _synth: bool = PrivateAttr(default=False)

    # DeerMem implements search() (case-insensitive substring over stored facts),
    # so it is valid for mode="tool" (the base invariant validator requires this
    # for tool mode). Backends without real search inherit the False default and
    # cannot be used with mode="tool".
    supports_search: ClassVar[bool] = True
    supports_agent_scoped_management: ClassVar[bool] = True

    @property
    def records_clearings(self) -> bool:
        """Whether the storage records a clearing in the step that makes it, so that the host need not."""
        return getattr(self._storage, "records_clearings", False)

    def with_storage(self, storage, *, synth: bool = False, brief: str | None = None):
        """Bind an isolated portable port without initializing file storage.

        No updater, queue, watermark, cache or retrieval connection is reused.
        The host owns scope admission. Model hooks are preserved; the ambient
        legacy-project hook cannot write outside an explicitly bound storage port.

        ``synth`` binds a synth's memory, which many people use: the run is given no
        summary of anyone, and the step that writes it labels each turn with its sender,
        writes no summary, and is told the synth's ``brief``. A caller that only reads
        or edits the memory, as its owner does, passes neither.
        """
        if not isinstance(storage, MemoryStorage):
            raise TypeError("An explicit MemoryStorage port is required")
        instance = self.model_copy()
        instance._synth = synth
        instance._config = (self._config.in_rows() if storage.keeps_items else self._config).model_copy(update={"project_memory": None})
        configure = getattr(storage, "configure", None)
        if callable(configure):
            configure(instance._config)
        instance._storage = storage
        instance._updater = MemoryUpdater(instance._config, storage, instance._llm, prompts_dir=instance._config.prompts_dir, callbacks=instance.callbacks, synth=synth, brief=brief)
        selected = getattr(storage, "synth_learning_prompt", None)
        if synth and isinstance(selected, str):
            from .deermem.core.prompt import default_synth_memory_update

            instance._updater.synth_memory_update = selected or default_synth_memory_update()
        instance._queue = MemoryUpdateQueue(instance._config, instance._updater)
        instance._retrieval_lock = threading.RLock()
        instance._retrieval_warmed_scopes = set()
        instance._retrieval_fully_warmed = False
        return instance

    def model_post_init(self, __context: Any) -> None:
        """Construct DeerMem's dependencies from ``self.backend_config``.

        Runs after pydantic's ``__init__`` validates the fields. Parses
        ``backend_config`` into a :class:`DeerMemConfig` (defaults apply when
        empty/None) and wires storage / patterns / llm / updater / queue (DI).
        """
        self._config = DeerMemConfig.from_backend_config(self.backend_config)
        self._storage = (self._config.make_storage or create_storage)(self._config)
        if self._config.fact_eviction_policy != "confidence" or self._config.fact_eviction_shadow_enabled:
            logger.info("The fact_eviction_* and eviction_* settings are for memories in files. A full memory in the database drops what was not used for the longest time.")
        # Load signal patterns at construction so a misconfigured patterns_dir
        # surfaces at startup, not on the first update. Compiled patterns are
        # cached by load_patterns.
        for _signal_name in SIGNAL_NAMES:
            load_patterns(_signal_name, patterns_dir=self._config.patterns_dir)
        # host_llm (host-injected default model) takes precedence over build_llm(model)
        # so zero-config DeerMem (empty `model`) still extracts via the app default,
        # mirroring pre-abstraction `model_name: null`. Standalone (no factory) -> None.
        self._llm = self._config.host_llm if self._config.host_llm is not None else build_llm(self._config.model)
        self._updater = MemoryUpdater(self._config, self._storage, self._llm, prompts_dir=self._config.prompts_dir, callbacks=self.callbacks)
        # Retrieval is derived data. The first search for a scope lazily
        # rebuilds it; Gateway warm-up performs the full rebuild off-loop.
        self._retrieval_lock = threading.RLock()
        self._retrieval_warmed_scopes: set[tuple[str | None, str | None]] = set()
        self._retrieval_fully_warmed = False
        # Validate the *global* explicit prompt templates at construction so a
        # misconfigured prompts_dir surfaces at startup rather than as a silent
        # dropped update. Per-agent overrides ({prompts_dir}/{agent}/*.yaml)
        # cannot be known here -- they are validated lazily at first use and
        # logged at ERROR by the updater's exception handler.
        # fact_extraction is dormant (not wired to any runtime caller); excluded.
        if self._config.prompts_dir is not None:
            _dummy_vars = {
                "current_memory": "{}",
                "conversation": "(validation)",
                "correction_hint": "",
                "staleness_review_section": "",
                "consolidation_section": "",
            }
            load_prompt("staleness_review", prompts_dir=self._config.prompts_dir).format(stale_facts="")
            load_prompt("consolidation", prompts_dir=self._config.prompts_dir).format(consolidation_groups="", max_groups=1)
            load_prompt_messages("memory_update", _dummy_vars, prompts_dir=self._config.prompts_dir)
        self._queue = MemoryUpdateQueue(self._config, self._updater)

    @classmethod
    def from_config(
        cls,
        backend_config: dict[str, Any] | None = None,
        *,
        mode: Literal["middleware", "tool"] = "middleware",
        **host_hooks: Any,
    ) -> DeerMem:
        """Build a DeerMem with dependencies wired, consuming host hooks.

        The factory passes host hooks (tracing, hidden-message filter,
        trace-context manager, a host-llm factory) as kwargs rather than
        injecting them into ``backend_config``; DeerMem merges the ones it
        consumes (DeerMemConfig fields) here, respecting explicit
        ``backend_config`` values. ``host_llm`` is built from the host factory
        only when no model is configured (host_llm takes precedence over
        ``build_llm(model)``; building an unused host default when a model
        exists would waste startup time). The actual dependency wiring runs in
        ``model_post_init`` (shared with direct construction).
        """
        config_dict = dict(backend_config or {})
        for key in (
            "should_keep_hidden_message",
            "trace_context_manager",
            "extraction_callback",
            "judge",
            "project_memory",
            "merge_queue_messages",
            "may_write",
            "still_to_learn",
            "make_storage",
            "embedding_settings",
            "embedding_lifetime",
            "embedding_submission",
        ):
            if key not in config_dict and key in host_hooks:
                config_dict[key] = host_hooks[key]
        if "host_llm" not in config_dict:
            model_cfg = config_dict.get("model")
            if not (isinstance(model_cfg, dict) and model_cfg.get("model")):
                host_llm_factory = host_hooks.get("host_llm_factory")
                if host_llm_factory is not None:
                    config_dict["host_llm"] = host_llm_factory()
        # callbacks is a base MemoryManager field (not DeerMemConfig); pass through.
        # config_dict carries the host hooks merged above so model_post_init can
        # parse them into DeerMemConfig (self._config, PrivateAttr). After wiring,
        # restore backend_config to the pure data the host passed (no injected
        # hooks) so the field stays serializable and matches the README contract
        # ("host hooks arrive as from_config kwargs, NOT in backend_config") --
        # the hooks live in self._config, not the backend_config field.
        instance = cls(backend_config=config_dict, mode=mode, callbacks=host_hooks.get("callbacks"))
        instance.backend_config = dict(backend_config or {})
        return instance

    def refresh_judge(self, judge: Any) -> None:
        """Replace the injected memory judge after a host config hot-reload.

        ``self._config`` is shared with the updater and the update queue, so
        mutating the parsed config reaches every judging call site without
        rebuilding storage, the LLM, or the queue. ``judge=None`` (both sides
        now off) disables judging on the next batch.
        """
        self._config.judge = judge

    # ── Write ────────────────────────────────────────────────────────────
    def add(
        self,
        thread_id: str,
        messages: list[Any],
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        """Filter, validate, detect signals, then enqueue (debounced).

        Mirrors the preprocessing that lived in ``MemoryMiddleware.after_agent``
        before the abstraction. The ``enabled`` gate and
        ``thread_id``/``user_id``/``trace_id`` resolution stay at the call site.
        """
        prepared = self._prepare_update(messages)
        if prepared is None:
            return
        filtered, signals = prepared
        # DeerMem owns the queue, so it owns the backpressure degradation: a
        # QueueFull here is logged + dropped so memory backpressure degrades to
        # "update skipped" rather than propagating into
        # MemoryMiddleware.after_agent and breaking the agent run (peer
        # middlewares self-guard the same way). The dropped update is re-fed
        # next turn (the middleware passes the full conversation each cycle, and
        # the watermark does not advance on a non-enqueued turn).
        try:
            self._queue.add(
                thread_id=thread_id,
                messages=filtered,
                agent_name=_resolve_agent_name(agent_name),
                user_id=user_id,
                trace_id=trace_id,
                signals=signals,
            )
        except QueueFull as e:
            logger.warning("Memory update rejected under backpressure (thread=%s): %s", thread_id, e)

    def add_nowait(
        self,
        thread_id: str,
        messages: list[Any],
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
        conversation: list[Any] | None = None,
    ) -> None:
        """Filter, validate, detect signals, then enqueue for immediate flush.

        Mirrors the preprocessing that lived in ``memory_flush_hook`` before
        the abstraction. Used right before summarization removes messages.

        ``conversation`` holds these messages and those that stay, in their order. What
        was learned of it already is left out; without it, all of ``messages`` is learned.
        """
        learned: set[str] = set()
        if conversation:
            learned = self._updater.learned_before_compaction(
                {message.id for message in messages if message.id},
                filter_messages_for_memory(conversation, should_keep_hidden_message=self._config.should_keep_hidden_message),
                thread_id=thread_id,
                agent_name=_resolve_agent_name(agent_name),
                user_id=user_id,
            )
        prepared = self._prepare_update(messages)
        if prepared is None:
            return
        filtered, signals = prepared
        filtered = [message for message in filtered if getattr(message, "id", None) not in learned]
        if not filtered:
            return
        # Defense-in-depth: the emergency path always admits under backpressure
        # (see _enqueue_locked), so QueueFull is not expected here -- but the
        # emergency flush is invoked from summarization_hook, so a propagated
        # exception would break summarization. Catch + log to be safe.
        try:
            self._queue.add_nowait(
                thread_id=thread_id,
                messages=filtered,
                agent_name=_resolve_agent_name(agent_name),
                user_id=user_id,
                signals=signals,
            )
        except QueueFull as e:
            logger.warning("Memory emergency flush rejected under backpressure (thread=%s): %s", thread_id, e)

    def _prepare_update(
        self,
        messages: list[Any],
    ) -> tuple[list[Any], frozenset[str]] | None:
        """Filter to user+final-AI messages, require a user turn, detect signals.

        Returns ``(filtered, signals)`` where ``signals`` is the set of signal
        classes detected in the recent turns, or ``None`` when there is no user
        turn, or neither a reply nor anything a person said.
        """
        filtered = filter_messages_for_memory(
            messages,
            should_keep_hidden_message=self._config.should_keep_hidden_message,
        )
        user_messages = [m for m in filtered if getattr(m, "type", None) == "human"]
        if not user_messages or not what_teaches(filtered):
            return None
        signals = detect_signals(filtered, patterns_dir=self._config.patterns_dir)
        return filtered, frozenset(signals)

    # ── Read ─────────────────────────────────────────────────────────────
    def get_context(
        self,
        user_id: str | None,
        *,
        agent_name: str | None = None,
        thread_id: str | None = None,
        query: str | None = None,
    ) -> str:
        """Load memory and format it for injection (plain text, no wrap).

        Middleware mode injects the selected agent's facts together with the
        user-global summaries. Tool mode injects only those global summaries;
        facts stay behind ``memory_search`` so they are not duplicated in the
        prompt and a later retrieval result.

        When ``query`` is provided and ``retrieval_relevance_enabled`` is
        true, facts are ranked against the query (lexical relevance combined
        with confidence, then optional diversity) before the token-budget
        selection. Without a query the legacy confidence ordering is kept.

        Format parameters come from DeerMem's own ``DeerMemConfig`` (set at
        construction from ``backend_config``). The ``enabled``/
        ``injection_enabled`` gate and the ``<memory>`` wrapping stay at the
        call site (``_get_memory_context``); this returns only the body.
        """
        if self._storage.keeps_items_of(user_id):
            return self._chosen(user_id, agent_name=agent_name, query=query)[0]
        injection_agent = None if self.mode == "tool" else _resolve_agent_name(agent_name)
        memory_data = _call_backend(lambda: self._updater.get_memory_data(agent_name=injection_agent, user_id=user_id))
        if self._synth:
            # Many people talk to it, so no summary of one is in front of a run, whatever the storage gives.
            memory_data = {**memory_data, "user": {}, "history": {}}
        relevance_enabled = self._config.retrieval_relevance_enabled and bool(query and query.strip())
        corpus_idf = None
        if relevance_enabled and self._config.retrieval_relevance_weight > 0:
            # Use the selected user/agent corpus, before budget-pool partitioning,
            # with the same bounded tokenizer and IDF as unfiltered search.
            facts = memory_data.get("facts", [])
            if isinstance(facts, list) and facts:
                corpus_idf = build_idf([tokenize(fact["content"]) for fact in facts if isinstance(fact, dict) and isinstance(fact.get("content"), str)])
        return format_memory_for_injection(
            memory_data,
            max_tokens=self._config.max_injection_tokens,
            use_tiktoken=(self._config.token_counting == "tiktoken"),
            guaranteed_categories=self._config.guaranteed_categories,
            guaranteed_token_budget=self._config.guaranteed_token_budget,
            query=query if relevance_enabled else None,
            relevance_weight=self._config.retrieval_relevance_weight if relevance_enabled else None,
            diversity_weight=self._config.retrieval_diversity_weight if relevance_enabled else None,
            idf=corpus_idf,
        )

    def context_with_note(
        self,
        user_id: str | None,
        *,
        agent_name: str | None = None,
        query: str | None = None,
        writers: Mapping[str, str] | None = None,
        note: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any] | None]:
        """What ``core/choose.py`` gives a conversation out of a memory in rows, and the note of it.

        A memory in files has no such note. In tool mode a person's run is given its items as
        well, beside the tools; a synth's looks for them itself, so nothing is chosen for it.
        What is given counts as used once a day.
        """
        if not self._storage.keeps_items_of(user_id):
            return super().context_with_note(user_id, agent_name=agent_name, query=query, writers=writers, note=note)
        # Only here, where a note says so, is a synth's run given what it has with its person.
        return self._chosen(user_id, agent_name=agent_name, query=query, writers=writers, note=note, **({"with_person": True} if self._synth else {}))

    def _chosen(
        self,
        user_id: str | None,
        *,
        agent_name: str | None,
        query: str | None,
        writers: Mapping[str, str] | None = None,
        note: dict[str, Any] | None = None,
        **storage: Any,
    ) -> tuple[str, dict[str, Any]]:
        if self.mode == "tool" and self._synth:
            return "", Note(()).to_json()
        old = Note.from_json(note)
        with mixed.reading(self._config, _question(query or "")) as (call, model):
            call = mixed.ready(call)
            now = datetime.now(UTC)
            if call:
                storage["model"] = model
            stored = _call_backend(lambda: self._storage.to_choose(agent_name=_resolve_agent_name(agent_name), user_id=user_id, earlier=old is not None, **storage))
            with stored.turn():
                if old is not None:
                    old = with_merged(old, {item.key for item in stored.items}, stored.earlier)
                persons, cleared = stored.persons[0] if stored.persons else None, dict([(stored.memory, stored.cleared), *([stored.persons] if stored.persons else [])])
                if persons is None:
                    shares = own_first(stored.memory, stored.others, self._config.max_injection_tokens)
                else:
                    shares = own_and_persons(stored.memory, persons, (writers or {}).get(user_id or ""), self._config.max_injection_tokens)
                present = readable(stored.items, shares=shares, now=now)
                fitting = rank_by_words(present, query or "", names={**(old.writers if old else {}), **(writers or {})}.values())
                room = self._room(query)
            if call and stored.vectors:
                matches = mixed.order(call, ((item.key, stored.vectors.get(item.key)) for item in present), word_order(present, fitting, room), 30)
                if matches is not None:
                    room = replace(room, matches=tuple(matches))
            with stored.turn():
                choice = choose(stored.by_use or present, fitting, shares=shares, room=room, now=now, writers=writers, old=old)
        used = [item for item in choice.items if item.key in choice.used]
        self.note_given({item.id: item.used_at for item in used if item.memory != persons}, agent_name=agent_name, user_id=user_id)
        if theirs := {item.id: item.used_at for item in used if item.memory == persons}:
            self._storage.note_given(theirs, agent_name=agent_name, user_id=user_id, with_person=True)
        return choice.text, note_of(choice, cleared=cleared, persons=persons).to_json()

    def look_at_copy(self, ids: Sequence[str], *, agent_name: str | None = None, user_id: str) -> tuple[str, Sequence[Any]]:
        """For ``memory/copies.py``, of a person's memory in rows: the mark of its last clearing, and those of *ids* that this reader still finds."""
        return self._items("look_at_copy", ids, agent_name=agent_name, user_id=user_id)

    def note_given(self, used: Mapping[str, datetime], *, agent_name: str | None = None, user_id: str | None = None) -> None:
        self._items("note_given", used, agent_name=agent_name, user_id=user_id)

    def _room(self, query: str | None) -> Room:
        config = self._config.in_rows()
        relevance = config.retrieval_relevance_enabled and bool(query and query.strip())

        return Room(
            max_tokens=config.max_injection_tokens,
            guaranteed=tuple(config.guaranteed_categories),
            guaranteed_tokens=config.guaranteed_token_budget,
            count=partial(_count_tokens, use_tiktoken=config.token_counting == "tiktoken"),
            relevance_weight=config.retrieval_relevance_weight if relevance else None,
            diversity_weight=config.retrieval_diversity_weight if relevance else 0.0,
        )

    def search(
        self,
        query: str,
        top_k: int = 5,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search through the configured retrieval adapter.

        Retrieval errors never make canonical memory unavailable: the existing
        case-insensitive substring path remains the last-resort fallback.

        With ``retrieval_relevance_enabled``, the opt-in relevance-aware
        strategy ranks every fact in scope (adapter-free, deterministic) and
        may return related facts without a literal substring match.

        In the database a configured embedding service can supplement the stored words.
        """
        return self._find(query, top_k, user_id=user_id, agent_name=agent_name, category=category, only_matching=False)

    def look_up(self, query: str, top_k: int = 10, *, user_id: str | None = None, agent_name: str | None = None) -> list[dict[str, Any]]:
        """:meth:`search`, but with ``retrieval_relevance_enabled`` as well only what shares a word with ``query``: a model must read that nothing was found."""
        return self._find(query, top_k, user_id=user_id, agent_name=agent_name, category=None, only_matching=True)

    def _find(self, query: str, top_k: int, *, user_id: str | None, agent_name: str | None, category: str | None, only_matching: bool) -> list[dict[str, Any]]:
        if not query or not query.strip() or top_k <= 0:
            return []
        resolved_agent_name = _resolve_agent_name(agent_name)
        in_rows = self._storage.keeps_items_of(user_id)
        if in_rows:
            results = _call_backend(lambda: self._search_rows(query, top_k=top_k, user_id=user_id, agent_name=resolved_agent_name, category=category, only_matching=only_matching))
        elif self._config.retrieval_relevance_enabled:
            results = self._relevance_search(
                query,
                top_k=top_k,
                user_id=user_id,
                agent_name=resolved_agent_name,
                category=category,
                only_matching=only_matching,
            )
        else:
            indexed = self._fts5_search(query, top_k=top_k, user_id=user_id, agent_name=resolved_agent_name, category=category)
            results = indexed or self._substring_search(
                query,
                top_k=top_k,
                user_id=user_id,
                agent_name=resolved_agent_name,
                category=category,
            )
        if results and (in_rows or self._config.fact_eviction_policy == EVICTION_POLICY_HYBRID_V1 or self._config.fact_eviction_shadow_enabled):
            try:
                self._storage.record_fact_accesses(
                    [str(fact["id"]) for fact in results if fact.get("id")],
                    agent_name=resolved_agent_name,
                    user_id=user_id,
                )
            except Exception as exc:
                # Usage is an eviction hint, never canonical memory. A sidecar
                # write failure must not make memory_search lose its results.
                logger.warning("Failed to record memory-search access heat (%s)", type(exc).__name__)
        return results

    def _search_rows(self, query: str, *, top_k: int, user_id: str | None, agent_name: str, category: str | None, only_matching: bool) -> list[dict[str, Any]]:
        with mixed.reading(self._config, query) as (call, model):
            call = mixed.ready(call)
            options = {"model": model} if call else {}
            rows = self._storage.to_rank(agent_name=agent_name, user_id=user_id, **options)
            if category is not None:
                if call and any(row.vector is None for row in rows):
                    call = None
                rows = [row for row in rows if row.category == category]
            candidates = rows
            if self._config.retrieval_relevance_enabled:
                if only_matching:
                    rows = [row for _, row in rank_items([rows], query)]
                chosen = search_items(rows, query, relevance_weight=self._config.retrieval_relevance_weight, diversity_weight=self._config.retrieval_diversity_weight, limit=top_k)
            else:
                chosen = [row for _, row in rank_items([rows], query, limit=top_k)]
                if not chosen:
                    # Signs that are in no word, such as an accent by itself.
                    literally = query.strip().lower()
                    chosen = sorted((row for row in rows if literally in row.text.lower()), key=lambda row: row.confidence, reverse=True)[:top_k]
            return self._storage.found(mixed.ranked(call, candidates, chosen, top_k))

    def search_memories(
        self,
        query: str,
        memories: Sequence[MemoryName],
        top_k: int = 5,
        *,
        category: str | None = None,
        instance_readers: Mapping[str, Callable[[], dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        """Rank the facts of all ``memories`` by relevance, then confidence.

        The order is that of ``rank_items`` over the facts of all of them. It ignores
        the index and every ``retrieval_*`` setting, so :meth:`search` for one of them
        may order the same facts differently. A memory in the database brings the words
        stored with its facts; one in files is read as a document, and its texts are cut
        here. The memories are read one after the other, and only facts that match are kept.
        """
        if not query.strip() or top_k <= 0:
            return []
        named: dict[tuple[Any, ...], MemoryName] = {}
        for name in memories:
            named.setdefault(_memory_key(name), name)
        config = self._config
        if not named or config.current_embedding() is None or any(isinstance(name, PersonMemoryName) and not self._storage.keeps_items_of(name.user_id) for name in named.values()):
            config = None
        with mixed.reading(config, query) as (call, model):
            call = mixed.ready(call)
            options = {"model": model} if call else {}
            parts = (self._facts_to_rank(key, named[key], None if call else category, instance_readers, **options) for key in sorted(named))
            if call:
                rows = []
                ready = True
                for part in parts:
                    seen = False
                    for fact in part:
                        seen = True
                        if fact.vector is None:
                            ready = False
                        if category is None or fact.row.category == category:
                            rows.append(fact)
                    if not seen:
                        ready = False
                chosen = [fact for _, fact in rank_items([rows], query, limit=top_k)]
                best = mixed.ranked(call, rows, chosen, top_k) if ready else chosen
            else:
                best = [fact for _, fact in rank_items(parts, query, limit=top_k)]
                # A question without a word reads nothing, but a memory that cannot be read must still be told.
                deque(map(list, parts), maxlen=0)
        return [{**fact.found([fact.row])[0], "memory": fact.memory} for fact in best]

    def _facts_to_rank(self, key: tuple[Any, ...], name: MemoryName, category: str | None, readers: Mapping[str, Any] | None, **options) -> Iterator[_Fact]:
        """The facts of one memory, which is read when the first of them is asked for."""
        if isinstance(name, InstanceMemoryName):
            reader = readers[name.instance_id]
            rows, found = _call_backend(lambda: reader.to_rank(**options)), reader.found
        elif not isinstance(name, PersonMemoryName):
            # Only in the database (``with_synth_storage.py``); the host refuses the name where there is none.
            theirs = self._storage.with_synth(name.user_id, name.instance_id)
            rows, found = _call_backend(lambda: theirs.to_rank(**options)), theirs.found
        elif self._storage.keeps_items_of(name.user_id):
            rows, found = _call_backend(lambda: self._storage.to_rank(agent_name=_resolve_agent_name(name.agent_name), user_id=name.user_id, **options)), self._storage.found
        else:
            for fact in self.get_memory(user_id=name.user_id, agent_name=name.agent_name).get("facts", []):
                if isinstance(fact.get("content"), str) and (category is None or fact.get("category") == category):
                    yield _Fact((*key, str(fact.get("id"))), fact["content"], fact.get("confidence"), None, None, name, fact, list)
            return
        for row in rows:
            if category is None or row.category == category:
                yield _Fact((*key, row.id), row.text, row.confidence, row.words, row.cutter, name, row, found)

    def _fts5_search(
        self,
        query: str,
        *,
        top_k: int,
        user_id: str | None,
        agent_name: str | None,
        category: str | None,
    ) -> list[dict[str, Any]]:
        """Return adapter results in the public fact shape (compatibility helper)."""
        agent_name = _resolve_agent_name(agent_name)
        search_facts = getattr(self._storage, "search_facts", None)
        scopes = [{"userId": user_id, "agentName": agent_name}]
        try:
            self._ensure_retrieval_scopes(scopes)
            indexed = (
                search_facts(
                    query,
                    scopes=scopes,
                    top_k=top_k,
                    mode="hybrid",
                    filters={"category": category} if category is not None else None,
                )
                if callable(search_facts)
                else []
            )
        except Exception as exc:
            # SQLite parser and adapter errors can quote the search text.
            logger.warning("Memory retrieval adapter failed (%s), using substring fallback", type(exc).__name__)
            indexed = []
        if indexed:
            return [_compat_document({"facts": [result.get("fact", result)]})["facts"][0] for result in indexed]

        return []

    def _substring_search(
        self,
        query: str,
        *,
        top_k: int,
        user_id: str | None,
        agent_name: str | None,
        category: str | None,
    ) -> list[dict[str, Any]]:
        query_lower = query.strip().lower()
        memory_data = _call_backend(lambda: self._updater.get_memory_data(agent_name=agent_name, user_id=user_id))
        matched = [fact for fact in memory_data.get("facts", []) if isinstance(fact.get("content"), str) and query_lower in fact["content"].lower() and (category is None or fact.get("category") == category)]
        matched.sort(key=_coerce_source_confidence, reverse=True)
        return _compat_document({"facts": matched[:top_k]})["facts"]

    def _relevance_search(
        self,
        query: str,
        *,
        top_k: int,
        user_id: str | None,
        agent_name: str | None,
        category: str | None,
        only_matching: bool,
    ) -> list[dict[str, Any]]:
        """Opt-in deterministic ranking over every fact in scope (issue #4495).

        Candidates are NOT limited to literal substring matches: all facts in
        the requested user/agent scope compete, ranked by lexical relevance
        combined with confidence, then diversified. The category filter still
        applies before the ``top_k`` slice. Caller-owned fact dicts are never
        mutated.
        """
        memory_data = _call_backend(lambda: self._updater.get_memory_data(agent_name=agent_name, user_id=user_id))
        facts = [fact for fact in memory_data.get("facts", []) if isinstance(fact.get("content"), str) and (category is None or fact.get("category") == category)]
        if only_matching:
            facts = rank_matching_facts(list(enumerate(facts)), query)
        if not facts:
            return []
        corpus_idf = build_idf([tokenize(fact["content"]) for fact in facts])
        return order_facts_for_query(
            facts,
            query,
            relevance_weight=self._config.retrieval_relevance_weight,
            diversity_weight=self._config.retrieval_diversity_weight,
            idf=corpus_idf,
            limit=top_k,
        )

    def _ensure_retrieval_scopes(self, scopes: list[dict[str, str | None]]) -> None:
        """Lazily rebuild every requested scope when warm-up was skipped."""
        if not hasattr(self, "_retrieval_lock"):
            self._retrieval_lock = threading.RLock()
        if not hasattr(self, "_retrieval_warmed_scopes"):
            self._retrieval_warmed_scopes = set()
        if not hasattr(self, "_retrieval_fully_warmed"):
            self._retrieval_fully_warmed = False
        rebuild = getattr(self._storage, "rebuild_index", None)
        if not callable(rebuild):
            return
        with self._retrieval_lock:
            if self._retrieval_fully_warmed:
                return
            status = getattr(self._storage, "retrieval_status", lambda: {"configured": True})()
            if not status.get("configured", True):
                self._retrieval_warmed_scopes.update((scope.get("userId"), scope.get("agentName")) for scope in scopes)
                return
            for scope in scopes:
                key = (scope.get("userId"), scope.get("agentName"))
                if key in self._retrieval_warmed_scopes:
                    continue
                try:
                    result = rebuild([scope])
                except Exception as exc:
                    logger.error("Failed to lazily rebuild memory retrieval index (%s)", type(exc).__name__)
                    continue
                if result.get("supported") and not result.get("fatal"):
                    self._retrieval_warmed_scopes.add(key)

    # ── Manage ───────────────────────────────────────────────────────────
    def get_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        if self._storage.keeps_items_of(user_id):
            return _call_backend(lambda: self._storage.shown(_resolve_agent_name(agent_name), user_id=user_id))
        memory_data = _call_backend(lambda: self._updater.get_memory_data(agent_name=_resolve_agent_name(agent_name), user_id=user_id))
        return _compat_document(memory_data)

    # delete_memory / export_memory inherit the base tier-2 default (raise
    # NotImplementedError) -- they are dead contract (zero callers; /memory/export
    # routes via get_memory), so DeerMem no longer repeats the raise.

    def forget_thread(self, thread_id: str) -> bool:
        return self._queue.forget_thread(thread_id)

    def cancel_by_agent(
        self,
        agent_name: str | None = None,
        *,
        user_id: str | None = None,
    ) -> int:
        """Drop pending debounce-queue contexts for a deleted or cleared scope.

        ``user_id=None`` matches the legacy no-user storage root only (same as
        ``clear_memory`` / ``clear_*_memory_data``), not every queued user.
        """
        if agent_name is None:
            return self._queue.cancel_by_agent(user_id=user_id, all_agents=True)
        return self._queue.cancel_by_agent(
            _resolve_agent_name(agent_name),
            user_id=user_id,
            all_agents=False,
        )

    def settle_writes(self, *, user_id: str | None = None) -> None:
        self._storage.settle_writes(user_id=user_id)

    def clear_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        # Cancel same-scope pending extraction before and after clearing so a
        # stale debounce timer cannot rewrite facts during/after the clear.
        self.cancel_by_agent(agent_name, user_id=user_id)
        if getattr(self._storage, "isolated_summaries", False):
            return _compat_document(_call_backend(lambda: self._storage.clear_all(user_id=user_id)))
        if agent_name is None:
            memory_data = _call_backend(lambda: self._updater.clear_all_memory_data(user_id=user_id))
        elif user_id is not None and callable(clear_one := getattr(self._storage, "clear_one", None)):
            memory_data = _call_backend(lambda: clear_one(agent_name=_resolve_agent_name(agent_name), user_id=user_id))
        else:
            memory_data = _call_backend(lambda: self._updater.clear_memory_data(agent_name=_resolve_agent_name(agent_name), user_id=user_id))
        self.cancel_by_agent(agent_name, user_id=user_id)
        return _compat_document(memory_data)

    def import_memory(
        self,
        memory_data: dict[str, Any],
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        if getattr(self._storage, "isolated_summaries", False) or user_id is not None and callable(getattr(self._storage, "replace_from_import", None)):
            document = _call_backend(lambda: self._storage.replace_from_import(memory_data, agent_name=_resolve_agent_name(agent_name), user_id=user_id, updater=self._updater))
            return document if self._storage.keeps_items_of(user_id) else _compat_document(document)
        if isinstance(facts := memory_data.get("facts") if isinstance(memory_data, dict) else None, list):
            # Only a memory in rows keeps an item for a time; here it stays.
            memory_data = {**memory_data, "facts": [{name: value for name, value in fact.items() if name != "expiresAt"} if isinstance(fact, dict) else fact for fact in facts]}
        imported = _call_backend(
            lambda: self._updater.import_memory_data(
                memory_data,
                agent_name=_resolve_agent_name(agent_name),
                user_id=user_id,
                replace_shared_summaries=agent_name is None,
            )
        )
        return _compat_document(imported)

    # ── Lifecycle ───────────────────────────────────────────────────────
    def shutdown_flush(self, timeout: float) -> bool:
        """Drain the debounce queue within ``timeout`` on graceful shutdown.

        Delegates to the queue's bounded synchronous flush, which waits for
        whichever batch holds the pending contexts (a debounce Timer can take
        them at any moment) and, while none does and items remain, drains on a
        daemon thread. The timeout is a real hard stop: the memory-update LLM
        call is synchronous and cannot be interrupted. Returns ``True`` only
        when the queue became idle within ``timeout``, the drain did not raise,
        and no batch that ran during the wait had a failed update.
        """
        return self._queue.flush_sync(timeout)

    def close(self) -> None:
        """Close derived retrieval resources after pending updates drain."""
        self._storage.close()

    # ── Tier 3 hooks (override the base defaults; warm/reload/fact CRUD) ──
    def warm(self) -> bool:
        """Pre-warm DeerMem's token-counting resources.

        Overrides the base tier-3 hook (default None = nothing to warm). The
        Gateway lifespan calls ``manager.warm()`` directly off the event loop;
        backends without heavy init inherit the None default (the host logs
        "skipping"). Returns True if the encoding loaded (or was already cached,
        or warming was unnecessary); False if tiktoken is unavailable or the
        download failed.
        """
        if self._config.retrieval_relevance_enabled:
            warm_tokenizer()
        if self._config.token_counting == "char":
            logger.info("token_counting='char'; tiktoken not used, skipping warm-up")
            return True
        return warm_tiktoken_cache()

    def warm_retrieval(self) -> bool:
        """Rebuild the complete derived retrieval index before serving traffic."""
        rebuild = getattr(self._storage, "rebuild_index", None)
        if not callable(rebuild):
            return True
        try:
            result = rebuild()
            if result.get("supported") is False:
                mode = "relevance ranking" if self._config.retrieval_relevance_enabled else "substring search"
                logger.info("Memory retrieval is using %s without an index", mode)
            index_ok = not bool(result.get("fatal"))
            failed = int(result.get("failed") or 0)
            if failed and index_ok:
                logger.warning(
                    "Memory retrieval index rebuilt with %d fact(s) skipped",
                    failed,
                )
            if index_ok:
                with self._retrieval_lock:
                    self._retrieval_fully_warmed = True
                    self._retrieval_warmed_scopes.clear()
            return index_ok
        except Exception as exc:
            logger.error("Failed to rebuild memory retrieval index during warm-up (%s)", type(exc).__name__)
            return False

    def reload_memory(
        self,
        *,
        user_id: str | None = None,
        agent_name: str | None = None,
    ) -> dict[str, Any]:
        """Drop the cached memory document and reload from disk."""
        if self._storage.keeps_items_of(user_id):
            return self.get_memory(user_id=user_id, agent_name=agent_name)  # Nothing of it is cached.
        memory_data = _call_backend(
            lambda: self._updater.reload_memory_data(
                agent_name=_resolve_agent_name(agent_name),
                user_id=user_id,
            )
        )
        return _compat_document(memory_data)

    def create_fact(
        self,
        content: str,
        category: str = "context",
        confidence: float = 0.5,
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
    ) -> tuple[dict[str, Any], str | None]:
        if self._storage.keeps_items_of(user_id):
            added = self.add_item(content, category, confidence, agent_name=agent_name, user_id=user_id)
            with after_storing():
                return self.get_memory(agent_name=agent_name, user_id=user_id), added.item and added.item["id"]
        memory_data, fact_id = _call_backend(
            lambda: self._updater.create_memory_fact(
                content,
                category=category,
                confidence=confidence,
                agent_name=_resolve_agent_name(agent_name),
                user_id=user_id,
            )
        )
        return _compat_document(memory_data), fact_id

    def delete_fact(
        self,
        fact_id: str,
        *,
        agent_name: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        if self._storage.keeps_items_of(user_id):
            self.remove_item(fact_id, agent_name=agent_name, user_id=user_id)
            with after_storing():
                return self.get_memory(agent_name=agent_name, user_id=user_id)
        memory_data = _call_backend(
            lambda: self._updater.delete_memory_fact(
                fact_id,
                agent_name=_resolve_agent_name(agent_name),
                user_id=user_id,
            )
        )
        return _compat_document(memory_data)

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
        if self._storage.keeps_items_of(user_id):
            self.change_item(fact_id, content, category, confidence, agent_name=agent_name, user_id=user_id)
            with after_storing():
                return self.get_memory(agent_name=agent_name, user_id=user_id)
        memory_data = _call_backend(
            lambda: self._updater.update_memory_fact(
                fact_id,
                content=content,
                category=category,
                confidence=confidence,
                agent_name=_resolve_agent_name(agent_name),
                user_id=user_id,
            )
        )
        return _compat_document(memory_data)

    # A page. A storage without ``keeps_items`` has it cut from the whole memory.
    @property
    def shows_items(self) -> bool:
        return self._storage.keeps_items

    def read_by(self, reader: Any) -> DeerMem:
        """The same backend, with its queue and its updater, for one reader, whom only the storage looks at. One bound by ``with_storage`` knows its own."""
        if not callable(read_by := getattr(self._storage, "read_by", None)):
            return self
        instance = self.model_copy()
        instance._storage = read_by(reader)
        return instance

    @property
    def item_limit(self) -> int | None:
        return (self._config.in_rows() if self._storage.keeps_items else self._config).max_facts

    def agent_memories(self, user_id: str) -> list[str]:
        """Agent names with personal items, including agents without a definition."""
        names = getattr(self._storage, "agent_memories", None)
        return _call_backend(lambda: names(user_id)) if names else []

    def page(self, *, before=None, search=None, limit=100, agent_name=None, user_id=None):
        if not self._storage.keeps_items_of(user_id):
            found = super().page(before=before, search=search, limit=limit, agent_name=agent_name, user_id=user_id)
            # Beside a database, what belongs to no account is still in files.
            found.limit, found.full = self._config.max_facts, found.total >= self._config.max_facts
            return found
        return self._items("page", before=before, search=search, limit=limit, agent_name=agent_name, user_id=user_id)

    # One item. A storage without ``keeps_items`` has the operations above do it.
    def _items(self, operation: str, *args: Any, agent_name: str | None, user_id: str | None, **more: Any) -> Any:
        return _call_backend(lambda: getattr(self._storage, operation)(*args, agent_name=_resolve_agent_name(agent_name), user_id=user_id, **more))

    def add_item(self, content, category="context", confidence=0.5, *, message=None, agent_name=None, user_id=None) -> MemoryItemAnswer:
        if not self._storage.keeps_items_of(user_id):
            return super().add_item(content, category, confidence, message=message, agent_name=agent_name, user_id=user_id)
        return MemoryItemAnswer(*self._items("add_item", content, category, confidence, message=message, agent_name=agent_name, user_id=user_id))

    def change_item(self, item_id, content=None, category=None, confidence=None, *, revision=None, message=None, agent_name=None, user_id=None) -> MemoryItemAnswer:
        if not self._storage.keeps_items_of(user_id):
            return super().change_item(item_id, content, category, confidence, revision=revision, message=message, agent_name=agent_name, user_id=user_id)
        return MemoryItemAnswer(*self._items("change_item", item_id, content, category, confidence, revision=revision, message=message, agent_name=agent_name, user_id=user_id))

    def remove_item(self, item_id, *, revision=None, message=None, agent_name=None, user_id=None) -> MemoryItemAnswer:
        if not self._storage.keeps_items_of(user_id):
            return super().remove_item(item_id, revision=revision, message=message, agent_name=agent_name, user_id=user_id)
        return MemoryItemAnswer(*self._items("remove_item", item_id, revision=revision, message=message, agent_name=agent_name, user_id=user_id))

    def read_item(self, item_id, *, agent_name=None, user_id=None) -> dict[str, Any] | None:
        if not self._storage.keeps_items_of(user_id):
            return super().read_item(item_id, agent_name=agent_name, user_id=user_id)
        return self._items("read_item", item_id, agent_name=agent_name, user_id=user_id)
