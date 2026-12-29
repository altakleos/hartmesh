"""People's memories as rows of the host's database, behind DeerMem's storage port.

``DatabaseMemoryStorage`` says what a call of the port does to the rows
(``persistence/memory_items.py``), ``PeoplesMemories`` who may, in the transaction
that does it. A clearing and an import set their time in that transaction too, so
there is no moment with the one and not the other, and ``clearings.py`` records
nothing beside it (``records_clearings``).

Order of the locks of a write, as the removal of an account takes them: the person's
account, shared; the synth, if it is about what they have with one, shared; the row of
the main chat's memory; the memory's own.

Nobody's memory is here yet: ``kept_in_database`` says where people's memories are.
"""

from __future__ import annotations

import copy
import functools
import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from deerflow.agents.memory.backends.deermem.deermem.core.choose import Stored
from deerflow.agents.memory.backends.deermem.deermem.core.learn import Said
from deerflow.agents.memory.backends.deermem.deermem.core.paths import DEFAULT_AGENT_BUCKET, validate_agent_name
from deerflow.agents.memory.backends.deermem.deermem.core.storage import (
    DOCUMENT_VERSION,
    MemoryCleared,
    MemoryOwnerGone,
    MemoryStorage,
    _learning,
    _scope_dict,
    create_empty_memory,
    create_storage,
    handed_over_at,
)
from deerflow.agents.memory.clearings import not_older
from deerflow.agents.memory.database_pool import WAIT_SECONDS, MemoryPool, close_pool, pool_of
from deerflow.agents.memory.item_storage import ItemStorage, accounts_of, importing, origins_now
from deerflow.agents.memory.manager import MemoryManagerError, MemoryReader
from deerflow.config.database_config import DatabaseConfig
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence import memory_items, memory_uses, memory_words
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.memory_clearings import WHOLE, MemoryClearingRow, read_now
from deerflow.persistence.memory_item_fields import for_person, for_run
from deerflow.persistence.memory_items import Held, Memory, PersonMemoryMarkRow, of_person
from deerflow.persistence.user.model import UserRow

logger = logging.getLogger(__name__)

# Not before what lies in files is moved here.
PEOPLE_MOVED = False
# A use is a hint for later: its note gives up its place in the pool after this.
_USE_SECONDS = 0.5
# A mark holds a message's id, which its sender can choose. A longer one is not kept.
_MARK_CHARS = 1024


def kept_in_database(memory: MemoryConfig, database: DatabaseConfig) -> bool:
    """Whether DeerMem's storage for people is the database; otherwise it is files.

    The settings alone say so. A database that cannot be opened is an error, never a reason for files.
    """
    from deerflow.agent_instances.memory import _settings_keep_instance_memory

    return PEOPLE_MOVED and database.backend in ("sqlite", "postgres") and _settings_keep_instance_memory(memory)


def storage_hook(memory: MemoryConfig) -> dict[str, Any]:
    """The host hook that gives the default backend this storage; empty where people's memories are in files."""
    if not PEOPLE_MOVED:
        return {}  # Without a look at the settings of the database, which a program may not have.
    from deerflow.config.app_config import get_app_config

    database = get_app_config().database
    if not kept_in_database(memory, database):
        return {}
    return {"make_storage": lambda config: _storage_at(database, config)}


def _storage_at(database: DatabaseConfig, config: Any) -> MemoryStorage:
    """The storage in this database. Nothing is asked of it yet, but its address or driver can be unusable.

    A run would end with a database's own error here. With this one it goes on without
    a memory, unless its settings say that it must have one.
    """
    try:
        return DatabaseMemoryStorage(config, pool_of(database.app_sync_sqlalchemy_url))
    except Exception as error:  # noqa: BLE001 -- whatever it is, it can hold the address and its password
        failed = type(error).__name__
    logger.warning("The database of people's memories cannot be used (%s)", failed)
    raise MemoryManagerError("The database of people's memories cannot be used")


# --- who may ---------------------------------------------------------------------------------


class PeoplesMemories:
    """Who may. ``write`` stores, for a person whose account is not deleted; ``empty`` only takes away. Both hold the account.

    The note of a use goes past this: it adds no row and waits for nobody's on PostgreSQL.
    """

    def __init__(self, pool: MemoryPool) -> None:
        self.pool = pool

    def read[T](self, work: Callable[[Session], T]) -> T:
        return self.pool.read(work)

    def write[T](self, user_id: str, work: Callable[[Session], T], *, with_synth: str | None = None, seconds: float = WAIT_SECONDS) -> T:
        """Store what *work* does, with the account held, so that its deletion comes before or after.

        *with_synth* is for what the person has with that synth, and holds the synth in the same way.
        """

        def admitted(session: Session) -> T:
            require_account(session, user_id, hold=True)
            if with_synth is not None:
                status = session.scalar(select(AgentInstanceRow.status).where(AgentInstanceRow.id == with_synth).with_for_update(read=True))
                if status in (None, "deleted"):
                    raise MemoryOwnerGone("Nothing more is remembered with this synth")
            return work(session)

        return self.pool.write(admitted, seconds=seconds)

    def empty[T](self, user_id: str, work: Callable[[Session], T]) -> T:
        """A write that only takes away. It holds the account too, and the removal of a deleted one makes it as well."""

        def held(session: Session) -> T:
            session.execute(select(UserRow.id).where(UserRow.id == user_id).with_for_update(read=True))
            return work(session)

        return self.pool.write(held)


def require_account(session: Session, user_id: str, *, hold: bool = False) -> None:
    """Refuse a deleted account. An id without one, as where nobody signs in, has a memory."""
    asked = select(UserRow.released_at).where(UserRow.id == user_id)
    if session.scalar(asked.with_for_update(read=True) if hold else asked) is not None:
        raise MemoryOwnerGone("Nothing more is remembered of this person")


def _cleared_mark(session: Session, user_id: str, agent_name: str | None) -> str:
    """What changes when this memory is cleared. Read it before the items: one that comes between is then found by the next look."""
    clearing = read_now(session, user_id, agent_name)
    if clearing is None:
        raise MemoryOwnerGone("Nothing more is remembered of this person")
    return clearing.cleared_at.isoformat() if clearing.cleared_at else ""


def _still_to_learn(session: Session, user_id: str, agent_name: str | None, messages: list[Any]) -> list[Any]:
    clearing = read_now(session, user_id, agent_name)
    if clearing is None:
        raise MemoryOwnerGone("Nothing more is remembered of this person")
    return not_older(messages, clearing)


def _require_not_cleared(session: Session, user_id: str) -> None:
    """Refuse a save of something its memory was cleared of since. Asked with the memory's row held, the answer stays true."""
    if (learning := _learning.get()) is not None:
        agent_name, messages = learning
        if len(_still_to_learn(session, user_id, agent_name, messages)) < len(messages):
            raise MemoryCleared("This memory was cleared of what was to be stored")


# --- when it was cleared ---------------------------------------------------------------------


def _now(row: MemoryClearingRow, column: str) -> None:
    """The time of a row never goes back."""
    now = datetime.now(UTC)
    setattr(row, column, max(getattr(row, column) or now, now))


def _note_cleared(session: Session, held: Held) -> None:
    """This memory was emptied, and the person's others were not."""
    if held.memory.agent_name == WHOLE:
        _now(held.row, "main_cleared_at")
    else:
        _now(held.row, "cleared_at")
    # Locked with the memory's own.
    _now(session.get_one(MemoryClearingRow, (held.memory.user_id, WHOLE)), "one_cleared_at")


# --- the port --------------------------------------------------------------------------------


def _memory(user_id: str, agent_name: str | None) -> Memory:
    if agent_name is not None:
        validate_agent_name(agent_name)
    return of_person(user_id, agent_name)


def _of_somebody(method):
    """Without a ``user_id`` the call goes to the files, where installations without accounts kept theirs."""

    @functools.wraps(method)
    def call(self, *args, user_id: str | None = None, **options):
        if user_id is None:
            return getattr(self._nobodys, method.__name__)(*args, user_id=None, **options)
        return method(self, *args, user_id=user_id, **options)

    return call


class DatabaseMemoryStorage(ItemStorage):
    """The memories of people. A call is one transaction on the pool's threads, and its caller waits.

    ``read_by`` gives it for one reader, the person on a page or a run. Unbound, it shows no
    more than a run may see.
    """

    # Clearing and importing set their time themselves.
    records_clearings = True

    def __init__(self, config: Any, pool: MemoryPool) -> None:
        self._config = config
        self._people = PeoplesMemories(pool)
        # Touches no file until it is asked. The search index is about people, so it has none.
        self._nobodys = create_storage(config.model_copy(update={"retrieval_adapter": ""}))
        self._reader = MemoryReader()

    def close(self) -> None:
        self._nobodys.close()
        close_pool(self._people.pool)

    # --- what ``ItemStorage`` asks --------------------------------------------------------

    def read_by(self, reader: MemoryReader) -> DatabaseMemoryStorage:
        bound = copy.copy(self)
        bound._reader = reader
        return bound

    def keeps_items_of(self, user_id: str | None) -> bool:
        return user_id is not None

    @property
    def _typed(self) -> bool:
        return self._reader.person

    @property
    def _thread(self) -> str | None:
        return self._reader.thread

    @property
    def _see(self) -> Callable[[Mapping[str, Any]], dict[str, Any]]:
        return for_person if self._typed else for_run

    def _actor(self, user_id: str) -> str:
        return user_id

    def _items_scope(self, agent_name: str | None, user_id: str) -> dict[str, str | None]:
        return _scope_dict(user_id, agent_name)

    def _admitted(self, work: Callable[[Session, Held], Any], agent_name: str | None, user_id: str, *, write: bool, accounts: Collection[str] = ()) -> Any:
        memory = _memory(user_id, agent_name)
        if not write:
            return self._people.read(lambda session: work(session, Held(memory, None)))

        def store(session: Session) -> Any:
            people = memory_items.hold_accounts(session, accounts)
            held = memory_items.lock(session, memory)._replace(people=people)
            _require_not_cleared(session, user_id)
            return work(session, held)

        return self._people.write(user_id, store)

    def _read(self, agent_name: str | None, user_id: str, *, whole: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        document = self._people.read(lambda session: memory_items.read_document(session, _memory(user_id, agent_name), whole=whole))
        return document, document["facts"]

    def _listed(self, agent_name: str | None, user_id: str) -> Sequence[Any]:
        return self._admitted(lambda session, held: memory_items.text_rows(session, held.memory), agent_name, user_id, write=False)

    # --- the whole memory -----------------------------------------------------------------

    @_of_somebody
    def load(self, agent_name: str | None = None, *, user_id: str) -> dict[str, Any]:
        if agent_name is None:
            # What the memories of a person share are summaries, and there are none here.
            return create_empty_memory()
        # An import answers with what it reads at its end.
        return self._read(agent_name, user_id, whole=importing.get())[0]

    @_of_somebody
    def reload(self, agent_name: str | None = None, *, user_id: str) -> dict[str, Any]:
        return self.load(agent_name, user_id=user_id)

    @_of_somebody
    def get_fact(self, fact_id: str, *, agent_name: str, user_id: str) -> dict[str, Any] | None:
        """One item, for somebody who is about to change it."""
        memory = _memory(user_id, agent_name)

        def read(session: Session) -> dict[str, Any] | None:
            require_account(session, user_id)
            return next(iter(memory_items.read_items(session, memory, [fact_id])), None)

        return self._people.read(read)

    @_of_somebody
    def apply_changes(
        self,
        change_set: dict[str, Any],
        *,
        agent_name: str | None = None,
        user_id: str,
        expected_manifest_revision: int | None = None,
        allow_manifest_rebase: bool = False,
        learned: Mapping[str, Said] | None = None,
        reviewed: Mapping[str, datetime] | None = None,
    ) -> dict[str, Any]:
        """*learned* and *reviewed* as in ``SqlMemoryStorage``."""
        if agent_name is None and (change_set.get("upserts") or change_set.get("deletes")):
            raise ValueError("agent_name is required for fact repository changes")
        revisions = {str(fact.get("id")): fact.get("revision") for fact in change_set.get("upserts") or []} | (change_set.get("upsertRevisions") or {})
        imported = self._imported(user_id)

        def store(session: Session, held: Held) -> dict[str, Any]:
            before = held.row.revision
            stored = memory_items.apply_changes(
                session,
                held,
                {**change_set, "upsertRevisions": revisions},
                scope=self._items_scope(agent_name, user_id),
                expected_revision=before if expected_manifest_revision is None else expected_manifest_revision,
                rebase=allow_manifest_rebase,
                take_by_hand=imported is not None,
                imported=imported,
                learned=origins_now(learned),
            )
            if reviewed:
                memory_items.review_again(session, held.memory, reviewed)
            # The memory then counts as cleared. The person's others stay as they are, also with a file for the main chat's.
            if imported and held.row.revision != before:
                _note_cleared(session, held)
            return {
                "complete": False,
                "version": DOCUMENT_VERSION,
                "revision": held.row.revision,
                "lastUpdated": held.row.changed_at.isoformat() if held.row.changed_at else "",
                "upsertedFacts": stored,
                "deletedFactIds": [str(key) for key in change_set.get("deletes") or []],
            }

        applied = self._admitted(store, agent_name, user_id, write=True, accounts=accounts_of(imported, learned))
        if imported and change_set.get("upserts"):
            # Too many texts to cut them all in the change.
            self._store_words(agent_name, user_id)
        return applied

    @_of_somebody
    def save(self, memory_data: dict[str, Any], agent_name: str | None = None, *, user_id: str, expected_revision: int | None = None) -> bool:
        """The whole memory in place of the one there is; what is equal is not written."""
        facts = memory_data.get("facts") if isinstance(memory_data, dict) else None
        if not isinstance(facts, list) or not all(isinstance(fact, dict) for fact in facts):
            # Taken for an empty memory, it would delete the one there is.
            raise ValueError("memory_data.facts must be a list of facts")
        there = self.load(agent_name, user_id=user_id)
        revisions = {fact["id"]: fact["revision"] for fact in there["facts"]}
        staying = {str(fact.get("id")) for fact in facts}
        self.apply_changes(
            {"upserts": facts, "upsertRevisions": {key: revisions.get(key) for key in staying}, "deletes": [key for key in revisions if key not in staying], "deleteRevisions": revisions},
            agent_name=agent_name,
            user_id=user_id,
            expected_manifest_revision=there["revision"] if expected_revision is None else expected_revision,
        )
        return True

    def clear_one(self, *, agent_name: str, user_id: str) -> dict[str, Any]:
        """Forget what one memory holds."""
        memory = _memory(user_id, agent_name)

        def clear(session: Session) -> dict[str, Any]:
            held = memory_items.lock(session, memory)
            held.row.number += 1
            _note_cleared(session, held)
            memory_items.clear(session, held)
            return memory_items.read_document(session, memory)

        return self._cleared(user_id, clear)

    @_of_somebody
    def clear_all(self, *, user_id: str) -> dict[str, Any]:
        """Forget everything of this person's, what they have with a synth included."""

        def clear(session: Session) -> dict[str, Any]:
            for row in memory_items.clear_person(session, user_id):
                row.number += 1
                _now(row, "cleared_at")
            return memory_items.read_document(session, of_person(user_id))

        return self._cleared(user_id, clear)

    def _cleared(self, user_id: str, clear: Callable[[Session], dict[str, Any]]) -> dict[str, Any]:
        document = self._people.empty(user_id, clear)
        self._people.pool.checkpoint()
        return document

    @_of_somebody
    def settle_writes(self, *, user_id: str) -> None:
        # Every write into a memory of this person's holds the main chat's row until it is stored.
        self._people.empty(user_id, lambda session: memory_items.lock(session, of_person(user_id)) and None)

    # --- learning ------------------------------------------------------------------------

    def before_extraction(self, user_id: str | None = None) -> None:
        if user_id is None:
            return self._nobodys.before_extraction(None)
        self._people.read(lambda session: require_account(session, user_id))

    @_of_somebody
    def still_to_learn(self, messages: list[Any], *, agent_name: str | None = None, user_id: str) -> list[Any]:
        return self._people.read(lambda session: _still_to_learn(session, user_id, agent_name, messages))

    @_of_somebody
    def get_extraction_watermark(self, thread_id: str, *, agent_name: str, user_id: str) -> list[str] | None:
        mark = PersonMemoryMarkRow
        this = _mark_key(user_id, agent_name, thread_id)
        return self._people.read(lambda session: session.scalar(select(mark.mark).filter_by(**this)))

    @_of_somebody
    def set_extraction_watermark(self, thread_id: str, watermark: list[str] | None, *, agent_name: str, user_id: str) -> None:
        """Keep the place learned up to, unless a later hand-over has set one. Clearing leaves it."""
        if watermark is not None and sum(map(len, watermark)) > _MARK_CHARS or len(thread_id) > PersonMemoryMarkRow.thread_id.type.length:
            return
        mark, this = PersonMemoryMarkRow, _mark_key(user_id, agent_name, thread_id)
        # Read here: the time is the hand-over's.
        handed_at, keep = handed_over_at.get() or datetime.now(UTC), self._config.watermark_max_keys

        def store(session: Session) -> None:
            _require_not_cleared(session, user_id)
            if watermark is None:
                session.execute(delete(mark).filter_by(**this))
                return
            insert = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
            new = insert(mark).values(**this, mark=list(watermark), handed_at=handed_at)
            session.execute(new.on_conflict_do_update(index_elements=list(this), set_={"mark": new.excluded.mark, "handed_at": new.excluded.handed_at}, where=mark.handed_at < new.excluded.handed_at))
            if keep > 0:
                of_memory = (mark.user_id == this["user_id"], mark.agent_name == this["agent_name"])
                oldest = select(mark.thread_id).where(*of_memory).order_by(mark.handed_at.desc()).offset(keep)
                session.execute(delete(mark).where(*of_memory, mark.thread_id.in_(oldest)).execution_options(synchronize_session=False))

        self._people.write(user_id, store)

    # --- a conversation's copy --------------------------------------------------------------

    def to_choose(self, *, agent_name: str | None = None, user_id: str, earlier: bool = False) -> Stored:
        """The items a run's choice is made from."""
        memory = _memory(user_id, agent_name)
        cleared, rows = self._people.read(lambda session: (_cleared_mark(session, user_id, agent_name), session.execute(memory_items.to_choose(memory, earlier=earlier)).all()))
        return self._stored(memory.agent_name, rows, cleared, earlier=earlier, agent_name=agent_name, user_id=user_id)

    def _store_words(self, agent_name: str | None, user_id: str) -> None:
        pool = self._people.pool
        memory_words.store_behind(pool, _memory(user_id, agent_name), lambda work, *, write: pool.write(work) if write else pool.read(work))

    def look_at_copy(self, ids: Collection[str], *, agent_name: str | None = None, user_id: str) -> tuple[str, Sequence[Any]]:
        """The mark of the last clearing, and those of *ids* that are still there and have not run out."""
        memory, now = _memory(user_id, agent_name), datetime.now(UTC)
        return self._people.read(lambda session: (_cleared_mark(session, user_id, agent_name), session.execute(memory_items.still_there(memory, ids, now=now)).all() if ids else []))

    def note_given(self, used: Mapping[str, datetime], *, agent_name: str | None = None, user_id: str) -> None:
        """Count that a run was given items, each with the time of its last use. Within a day that says nothing new."""
        memory, now, pool = _memory(user_id, agent_name), datetime.now(UTC), self._people.pool
        if ids := frozenset(id_ for id_, used_at in used.items() if used_at < now - memory_items.USED_AGAIN_AFTER):
            memory_uses.NOTES.put(lambda: pool.write(lambda session: memory_items.count_use(session, memory, ids, at=now), seconds=_USE_SECONDS))

    # --- use -----------------------------------------------------------------------------

    @_of_somebody
    def record_fact_accesses(self, fact_ids: list[str], *, agent_name: str, user_id: str, accessed_at: datetime | None = None) -> None:
        """Handed to a thread of its own, so that whoever found the facts does not wait."""
        memory, ids, at, pool = _memory(user_id, agent_name), frozenset(fact_ids), accessed_at or datetime.now(UTC), self._people.pool
        # It only touches rows that are there, so nobody has to ask whose account that is.
        memory_uses.NOTES.put(lambda: pool.write(lambda session: memory_items.count_use(session, memory, ids, at=at, always=True), seconds=_USE_SECONDS))

    get_fact_usage = _of_somebody(ItemStorage.get_fact_usage)
    record_capacity_eviction = _of_somebody(ItemStorage.record_capacity_eviction)

    @_of_somebody
    def clear_fact_metadata(self, *, agent_name: str, user_id: str, fact_ids: list[str] | None = None) -> None:
        # An item's row holds its use and goes with it.
        return None


def _mark_key(user_id: str, agent_name: str | None, thread_id: str) -> dict[str, str]:
    memory = _memory(user_id, agent_name or DEFAULT_AGENT_BUCKET)
    return {"user_id": memory.user_id, "agent_name": memory.agent_name, "thread_id": thread_id}
