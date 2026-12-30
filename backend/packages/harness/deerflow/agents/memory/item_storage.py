"""What the storages of people's and of synths' memories do alike with the items in the database.

Each of the two says who may (``_admitted``), for whom it is bound (``_typed``,
``_thread``, ``_see``) and how it reads a whole memory; the rest is here, once.
The rows themselves are ``persistence/memory_items.py``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from deerflow.agents.memory.backends.deermem.deermem.core.choose import OTHERS_TOO, Item, Key, Stored, digest
from deerflow.agents.memory.backends.deermem.deermem.core.learn import StoredItem
from deerflow.agents.memory.backends.deermem.deermem.core.relevance import cutter, stored_words
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryStorage
from deerflow.agents.memory.backends.deermem.deermem.core.updater import checked_import_facts
from deerflow.agents.memory.manager import MemoryFull, MemoryTooLarge, PersonMemoryName
from deerflow.agents.memory.pages import Entry, MemoryPage, cut, mark_of, searched
from deerflow.persistence import memory_items, memory_learned
from deerflow.persistence.clock import from_text
from deerflow.persistence.memory_item_fields import EXPIRES_AT, HAND, IMPORT, REPLY, SHORT_LIVED_AT_MOST, Origin, end_of_file_item, for_run, known_origin
from deerflow.persistence.memory_items import Held, Memory, MemoryItemRow
from deerflow.persistence.thread_meta.beginning import OLD, beginning_of
from deerflow.persistence.thread_meta.model import ThreadMetaRow

# What the learning step calls the memory of the main chat, beside the names of agents.
MAIN_CHAT = "the main chat"


def at_its_turn(imported: Origin | None) -> Origin | None:
    """With the memory held: whatever was said or done before now is older than the file."""
    return imported and replace(imported, at=datetime.now(UTC).isoformat())


class ItemStorage(MemoryStorage):
    """The calls on single items, for one kind of memory. Its subclass gives the methods that raise here."""

    keeps_items = True
    #: Whether items that hold for a time are kept: in a person's memory only.
    short_lived = False
    _config: Any

    # ── What the subclass says ───────────────────────────────────────────
    @property
    def _typed(self) -> bool:
        """Whether a person acts on a page here, who types what is added; otherwise it is a run."""
        raise NotImplementedError

    @property
    def _thread(self) -> str | None:
        """The conversation of the run."""
        raise NotImplementedError

    @property
    def _see(self) -> Callable[[Mapping[str, Any]], dict[str, Any]]:
        """``for_run``, ``for_owner`` or ``for_person``."""
        raise NotImplementedError

    def _actor(self, user_id: str | None) -> str:
        """The account of whoever acts."""
        raise NotImplementedError

    def _items_scope(self, agent_name: str | None, user_id: str | None) -> dict[str, str | None]:
        raise NotImplementedError

    def _names(self, agent_name: str | None, user_id: str | None) -> memory_items.Memory:
        """The columns that say whose an item is."""
        raise NotImplementedError

    def _admitted(self, work: Callable[[Session, Held], Any], agent_name: str | None, user_id: str | None, *, write: bool, accounts: Collection[str] = ()) -> Any:
        """``work(session, held)`` in one transaction, if this use is allowed. Only a write has the memory's row for sure, and it holds *accounts*."""
        raise NotImplementedError

    def _rows(self, agent_name: str | None, user_id: str | None, *, whole: bool, also: Sequence[Any] = (), to_learn: bool = False) -> tuple[dict[str, Any], Sequence[Any]]:
        """The memory without its items, and then all of them as ``memory_items.every_row`` gives them; *to_learn* with those of the person's other memories that take part."""
        raise NotImplementedError

    def _put_in_place(self, planned: memory_items.Planned, imported: Origin, revision: int, agent_name: str | None, user_id: str | None) -> dict[str, Any]:
        """Write what an import plans for the memory of this *revision*, or raise ``MemoryManifestRevisionConflict``; the memory without its items.

        What was said or learned before counts as cleared if anything changed.
        """
        raise NotImplementedError

    def _listed(self, agent_name: str | None, user_id: str | None) -> Sequence[Any]:
        """The ``text_rows`` of every item."""
        raise NotImplementedError

    def _named_by(self, memory: Memory, item: dict[str, Any]) -> dict[str, Any]:
        """An item of *memory* under the id its reader knows it by."""
        return item

    @property
    def _finds_all(self) -> bool:
        """Whether a search is over all memories of the person."""
        return False

    def _store_words(self, agent_name: str | None, user_id: str | None) -> None:
        """Have the words that are missing here stored behind the caller, by ``memory_words.store_behind``."""
        raise NotImplementedError

    def _read(self, agent_name: str | None, user_id: str | None, *, whole: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """What the memory's own row says, and all items."""
        document, rows = self._rows(agent_name, user_id, whole=whole)
        return document, memory_items.items_of(rows, whole=whole)

    # ── For whom it is bound ─────────────────────────────────────────────
    def as_shown(self, item: Mapping[str, Any]) -> dict[str, Any]:
        """An item as ``load`` gives it, or with the host's fields, with what this reader may see of it."""
        see = self._see
        return see(item if "origin" in item or see is for_run else {**item, "origin": known_origin(item)})

    def shown(self, agent_name: str | None = None, *, user_id: str | None = None) -> dict[str, Any]:
        """The whole memory as this reader may see it."""
        document, items = self._read(agent_name, user_id, whole=self._see is not for_run)
        return {**document, "facts": [self.as_shown(item) for item in items]}

    # ── One item ─────────────────────────────────────────────────────────
    def _act(self, operation, *args, agent_name, user_id, message=None, **more):
        """Do one thing with one item now.

        The outcome, the item as this reader may see it, how many there are, the revision, and
        the other memory of the person's that the item is in, if it is.
        """
        typed, actor = self._typed, self._actor(user_id)
        thread = None if typed else self._thread

        def act(session, held):
            # Now that it is its turn: of two at once the later one has the later time.
            at = datetime.now(UTC).isoformat()
            origin = Origin(HAND, at, by_id=actor) if typed else Origin(REPLY, at, thread=thread, message=message)
            done = operation(session, held, *args, origin=origin, **more)
            elsewhere = done.memory if isinstance(done, memory_items.DoneElsewhere) else None
            memory = elsewhere or held.memory
            item = memory_items.read_items(session, memory, {done.id}, whole=True) if done.id else []
            total = memory_items.count_items(session, held.memory, among_all=typed and held.among_all)
            return done.outcome, [self._named_by(memory, one) for one in item], total, held.row.revision, elsewhere

        outcome, item, total, revision, elsewhere = self._admitted(act, agent_name, user_id, write=True, accounts=(actor,) if typed else ())
        return outcome, self.as_shown(item[0]) if item else None, total, revision, elsewhere and PersonMemoryName(elsewhere.user_id, elsewhere.agent_name or None)

    def _room(self):
        return {"limit": self._config.max_facts, "notes": self._config.eviction_audit_max_entries}

    def add_item(self, content, category, confidence, *, message=None, agent_name=None, user_id=None):
        scope = self._items_scope(agent_name, user_id)
        outcome, *answer = self._act(memory_items.add_item, content, category=category, confidence=confidence, scope=scope, message=message, agent_name=agent_name, user_id=user_id, **self._room())
        if outcome == memory_items.THERE and not self._typed:
            raise ValueError("Duplicate fact")
        return answer

    def _act_on(self, item_id, operation, *, agent_name, user_id, **more):
        """``_act`` on an item that is there; ``KeyError`` if it isn't."""
        return self._act(operation, item_id, agent_name=agent_name, user_id=user_id, **more)

    def change_item(self, item_id, content, category, confidence, *, revision=None, message=None, agent_name=None, user_id=None):
        new = {"content": content, "category": category, "confidence": confidence, "scope": self._items_scope(agent_name, user_id)}
        outcome, *answer = self._act_on(item_id, memory_items.change_item, revision=revision, message=message, agent_name=agent_name, user_id=user_id, **new, **self._room())
        if outcome == memory_items.FULL:
            raise MemoryFull(self._config.max_facts)
        return answer

    def remove_item(self, item_id, *, revision=None, message=None, agent_name=None, user_id=None):
        return self._act_on(item_id, memory_items.remove_item, revision=revision, message=message, agent_name=agent_name, user_id=user_id)[1:]

    def read_item(self, item_id, *, agent_name=None, user_id=None):
        found = self._admitted(lambda session, held: memory_items.read_items(session, held.memory, memory_items.findable(item_id), whole=True), agent_name, user_id, write=False)
        return self.as_shown(found[0]) if found else None

    # ── The learning step ────────────────────────────────────────────────
    def items_to_learn(self, *, agent_name=None, user_id=None):
        """The memory without its items, and all of them whole for the step that learns; what it shows a model is its own affair.

        With them those of the other memories that whoever learns reads, by the same statement.
        """
        also = (MemoryItemRow.review_at, MemoryItemRow.words, MemoryItemRow.cutter, MemoryItemRow.instance_id, MemoryItemRow.user_id, MemoryItemRow.agent_name)
        service = self._config.current_embedding() if self._config else None
        model = service.model_id if service else None
        if model:
            also += (memory_items.vector_for(model),)
        document, rows = self._rows(agent_name, user_id, whole=True, also=also, to_learn=True)
        own, found = self._names(agent_name, user_id), []
        for row, item in zip(rows, memory_items.items_of(rows, whole=True), strict=True):
            memory = Memory(row.instance_id, row.user_id, row.agent_name)
            owner = None if memory == own else row.agent_name or MAIN_CHAT
            found.append(StoredItem(self._named_by(memory, item), row.review_at, row.words, row.cutter, owner, model, row.vector if model else None))
        return document, found

    def _placed(self, held: Held, item_id: str) -> tuple[Memory, str]:
        """The memory of an item that ``items_to_learn`` gave under this id, and its id there."""
        return held.memory, item_id

    def _learned_in(self, thread_id: str | None) -> str | None:
        """The conversation that a lesson is taken from, if it can be told."""
        return thread_id

    def learn(self, lesson, *, thread_id, agent_name=None, user_id=None):
        """Store what was learned from a conversation, as far as ``memory_learned.py`` allows; how often each outcome came about."""
        thread_id, scope = self._learned_in(thread_id), self._items_scope(agent_name, user_id)

        def store(session, held):
            thread = session.get(ThreadMetaRow, thread_id) if thread_id else None
            # If it cannot be told when a conversation began, it is old.
            began, began_as = (OLD, None) if thread is None else (beginning_of(thread.began_at, thread.created_at), thread.began_as)
            return memory_learned.store_lesson(session, held, lesson, scope=scope, began=began, began_as=began_as, placed=lambda item_id: self._placed(held, item_id), **self._room())

        return self._admitted(store, agent_name, user_id, write=True, accounts=lesson.people)

    # ── A page ───────────────────────────────────────────────────────────
    def page(self, *, before, search, limit, agent_name=None, user_id=None):
        """A page of the items, the newest first, as this reader may see them."""
        most, query = self._config.max_facts, searched(search)
        found, after, counts, rows = 0, None, None, []
        if query:
            listed = self._listed(agent_name, user_id)
            counts = (len(listed), sum(row.expires_at is None for row in listed), sum(row.expires_at is None and row.by_hand for row in listed))
            page, found, after = cut((Entry(row.made_at, row.n, row.id, row.text) for row in listed), before=before, query=query, limit=limit)
            if page:
                numbers = [entry.order for entry in page]
                rows = self._admitted(lambda session, held: memory_items.rows_numbered(session, held.memory, numbers), agent_name, user_id, write=False)
        else:

            def read(session, held):
                return memory_items.page_counts(session, held.memory), memory_items.page_rows(session, held.memory, before=before, limit=limit + 1)

            counts, rows = self._admitted(read, agent_name, user_id, write=False)
            found, more, rows = counts[0], len(rows) > limit, rows[:limit]
            after = mark_of(rows[-1].made_at, rows[-1].id) if more else None
        total, lasting, typed = counts
        items = [self.as_shown(item) for item in memory_items.items_of(rows, whole=True)]
        return MemoryPage(items=items, found=found, total=total, limit=most, full=lasting >= most, only_by_hand=lasting >= most and typed == lasting, next=after)

    # ── A file ───────────────────────────────────────────────────────────
    def replace_from_import(self, memory_data, *, agent_name, user_id, updater=None):
        """Put the facts of a file in place of the memory. More than the memory holds raise ``MemoryTooLarge``; it never drops some of them.

        An import brings facts and nothing else: no summary of anyone, and no conversation a fact was learned in.
        The thread ids of an export (or of anybody's document) are not kept; what somebody imports is theirs.
        What is slow for a large memory is done here, on the caller's thread, between a read and a write.
        """
        if not isinstance(memory_data, dict):
            raise ValueError("memory_data")
        facts, most = memory_data.get("facts"), self._config.max_facts
        if isinstance(facts, list) and len(facts) > most + (SHORT_LIVED_AT_MOST if self.short_lived else 0):
            raise MemoryTooLarge(most)
        facts = self._of_file(checked_import_facts(facts))
        if sum(EXPIRES_AT not in fact for fact in facts) > most:
            raise MemoryTooLarge(most)
        # One moment for it all: what had not run out when it was read is there until the file is in place.
        with memory_items.as_of(None):
            before, rows = self._rows(agent_name, user_id, whole=True, also=(MemoryItemRow.n,))
            imported = Origin(IMPORT, datetime.now(UTC).isoformat(), by_id=self._actor(user_id))
            planned, staying = memory_items.plan_import(self._names(agent_name, user_id), rows, facts, scope=self._items_scope(agent_name, user_id), imported=imported)
            document = self._put_in_place(planned, imported, before["revision"], agent_name, user_id)
        if planned.other or planned.new:
            # Too many texts to cut them all before the answer.
            self._store_words(agent_name, user_id)
        return {**document, "facts": [self.as_shown(item) for item in memory_items.items_after(planned, staying)]}

    def _of_file(self, facts: list[Any]) -> list[Any]:
        """The facts of a file as this memory takes them. A short-lived one that has run out is left out."""
        found, now = [], datetime.now(UTC).isoformat()
        for fact in facts:
            if not isinstance(fact, dict):
                found.append(fact)
                continue
            fact = {**fact, "source": "import"}
            ends = end_of_file_item(fact.pop(EXPIRES_AT, None)) if self.short_lived else None
            if ends is None:
                found.append(fact)
            elif ends > now:
                found.append({**fact, EXPIRES_AT: ends})
        return found

    # ── A run's choice, and a search ─────────────────────────────────────
    def _stored(
        self,
        name: str,
        found: str | Sequence[Any] | None,
        cleared: str,
        *,
        earlier: bool,
        agent_name: str | None = None,
        user_id: str | None = None,
        key: Callable[[Any], Key] | None = None,
    ) -> Stored:
        """What ``memory_items.to_choose`` found as the choice takes it. *cleared* changes with every clearing.

        *key* says in which memory a row is, and its id for this reader, where the run reads others too.
        """
        rows = memory_items.listed(found)
        self._want_words(rows, agent_name, user_id)
        by, items = cutter(), []
        for row in rows:
            id_, text, category, confidence, used_at, by_hand, made_at, words, cut_by, avoid, *_more = row
            memory, known_by = key(row) if key else (name, id_)
            # What has no words is cut here, once for all that compare them.
            items.append(Item(memory, known_by, text, category, confidence, from_text(used_at), bool(by_hand), from_text(made_at).date(), None, words if cut_by == by else stored_words(text), by, avoid))
        old = {key(row) if key else (name, row.id): tuple(digest(text["text"]) for text in json.loads(row.earlier)) for row in rows if row.earlier} if earlier else {}
        others = (OTHERS_TOO, *sorted({row.agent_name for row in rows} - {name})) if key else ()
        vectors = {item.key: row.packed for item, row in zip(items, rows, strict=True)} if any(row.packed is not None for row in rows) else {}
        return Stored(name, tuple(items), cleared, old, others, vectors=vectors)

    def to_rank(self, *, agent_name: str | None = None, user_id: str | None = None, model: str | None = None) -> Sequence[Any]:
        """All items that have not run out, as ``relevance.rank_items`` takes them. ``found`` makes items of the few that are wanted."""
        row = MemoryItemRow
        also = (row.n.label("key"), row.words, row.cutter, row.expires_at, row.instance_id, row.user_id, row.agent_name)
        if model:
            also += (memory_items.vector_for(model),)
        rows = self._rows_to_rank(agent_name, user_id, also)
        now = datetime.now(UTC)
        rows = [row for row in rows if not (row.expires_at and row.expires_at <= now)]
        self._want_words(rows, agent_name, user_id)
        return rows

    def _rows_to_rank(self, agent_name: str | None, user_id: str | None, also: Sequence[Any]) -> Sequence[Any]:
        return self._admitted(lambda session, held: memory_items.read_rows(session, held.memory, also=also, among_all=self._finds_all), agent_name, user_id, write=False)

    def found(self, rows: Sequence[Any]) -> list[dict[str, Any]]:
        """What this reader may see of the items in these rows of ``to_rank``, in their order. It reads nothing."""
        return [self.as_shown(self._named_by(Memory(row.instance_id, row.user_id, row.agent_name), item)) for row, item in zip(rows, memory_items.items_of(rows), strict=True)]

    def _want_words(self, rows: Sequence[Any], agent_name: str | None, user_id: str | None) -> None:
        by = cutter()
        if any(row.cutter != by for row in rows):
            self._store_words(agent_name, user_id)

    # ── Use ──────────────────────────────────────────────────────────────
    def get_fact_usage(self, *, agent_name, user_id=None):
        """When each fact was last used, as one use: a row keeps the time and no count."""

        def read(session, held):
            return session.execute(select(MemoryItemRow.id, MemoryItemRow.used_at).where(memory_items.where(held.memory))).all()

        return {id_: {"accessCount": 1, "accessHeat": 1.0, "lastAccessedAt": used_at.isoformat()} for id_, used_at in self._admitted(read, agent_name, user_id, write=False)}

    def record_capacity_eviction(self, decision, *, max_facts, agent_name, user_id=None, occurred_at=None, shadow_decision=None):
        """Note the ids of what was dropped, as ``memory_items.make_room`` does."""
        most = min(memory_items.NOTES_OF_DROPPED, self._config.eviction_audit_max_entries)
        if not decision.evicted or most == 0:
            return
        ids = [item.fact_id for item in decision.evicted]
        self._admitted(lambda _session, held: memory_items.note_dropped(held, ids, max_facts, most=most), agent_name, user_id, write=True)
