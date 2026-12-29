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

import functools
import logging
from collections.abc import Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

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
from deerflow.agents.memory.manager import MemoryManagerError
from deerflow.config.database_config import DatabaseConfig
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence import memory_items
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.memory_clearings import WHOLE, MemoryClearingRow, read_now
from deerflow.persistence.memory_items import Held, Memory, PersonMemoryMarkRow, of_person
from deerflow.persistence.user.model import UserRow

logger = logging.getLogger(__name__)

# Not before what lies in files is moved here.
PEOPLE_MOVED = False
# A use is a hint for later: nobody waits longer than this for its note.
_USE_SECONDS = 0.5
# A mark holds a message's id, which its sender can choose. A longer one is not kept.
_MARK_CHARS = 1024
# Set while an import runs: its one change replaces the memory and clears it.
_importing: ContextVar[bool] = ContextVar("person_memory_import", default=False)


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
    return {"make_storage": lambda config: _storage_at(database.app_sync_sqlalchemy_url, config)}


def _storage_at(url: str, config: Any) -> MemoryStorage:
    """The storage in this database. Nothing is asked of it yet, but its address or driver can be unusable.

    A run would end with a database's own error here. With this one it goes on without
    a memory, unless its settings say that it must have one.
    """
    try:
        return DatabaseMemoryStorage(config, pool_of(url))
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


class DatabaseMemoryStorage(MemoryStorage):
    """The memories of people. A call is one transaction on the pool's threads, and its caller waits."""

    # Clearing and importing set their time themselves.
    records_clearings = True

    def __init__(self, config: Any, pool: MemoryPool) -> None:
        self._config = config
        self._people = PeoplesMemories(pool)
        # Touches no file until it is asked. The search index is about people, so it has none.
        self._nobodys = create_storage(config.model_copy(update={"retrieval_adapter": ""}))

    def close(self) -> None:
        self._nobodys.close()
        close_pool(self._people.pool)

    @_of_somebody
    def load(self, agent_name: str | None = None, *, user_id: str) -> dict[str, Any]:
        if agent_name is None:
            # What the memories of a person share are summaries, and there are none here.
            return create_empty_memory()
        memory = _memory(user_id, agent_name)
        return self._people.read(lambda session: memory_items.read_document(session, memory))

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
    ) -> dict[str, Any]:
        if agent_name is None and (change_set.get("upserts") or change_set.get("deletes")):
            raise ValueError("agent_name is required for fact repository changes")
        memory = _memory(user_id, agent_name)
        revisions = {str(fact.get("id")): fact.get("revision") for fact in change_set.get("upserts") or []} | (change_set.get("upsertRevisions") or {})

        def store(session: Session) -> dict[str, Any]:
            held = memory_items.lock(session, memory)
            _require_not_cleared(session, user_id)
            before = held.row.revision
            stored = memory_items.apply_changes(
                session,
                held,
                {**change_set, "upsertRevisions": revisions},
                scope=_scope_dict(user_id, agent_name),
                expected_revision=before if expected_manifest_revision is None else expected_manifest_revision,
                rebase=allow_manifest_rebase,
                take_by_hand=_importing.get(),
            )
            if _importing.get() and held.row.revision != before:
                _note_cleared(session, held)
            return {
                "complete": False,
                "version": DOCUMENT_VERSION,
                "revision": held.row.revision,
                "lastUpdated": held.row.changed_at.isoformat() if held.row.changed_at else "",
                "upsertedFacts": stored,
                "deletedFactIds": [str(key) for key in change_set.get("deletes") or []],
            }

        return self._people.write(user_id, store)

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

    def replace_from_import(self, memory_data: dict[str, Any], *, agent_name: str, user_id: str, updater: Any) -> dict[str, Any]:
        """An import into one memory: its items are replaced and it counts as cleared, if that changed anything.

        The other memories of the person stay as they are, also with an import into the main chat's.
        """
        token = _importing.set(True)
        try:
            return updater.import_memory_data(memory_data, agent_name=agent_name, user_id=user_id, replace_shared_summaries=False)
        finally:
            _importing.reset(token)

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

    # --- use -----------------------------------------------------------------------------

    @_of_somebody
    def record_fact_accesses(self, fact_ids: list[str], *, agent_name: str, user_id: str, accessed_at: datetime | None = None) -> None:
        memory, at = _memory(user_id, agent_name), accessed_at or datetime.now(UTC)
        # It only touches rows that are there, so nobody has to ask whose account that is.
        self._people.pool.write(lambda session: memory_items.count_use(session, memory, fact_ids, at=at, always=True), seconds=_USE_SECONDS)

    # An item's row holds its use and the memory's row what was dropped (``make_room``), so
    # beside them nothing is kept of a person's.

    @_of_somebody
    def get_fact_usage(self, *, agent_name: str, user_id: str) -> dict[str, dict[str, Any]]:
        return {}

    @_of_somebody
    def record_capacity_eviction(self, decision: Any, *, max_facts: int, agent_name: str, user_id: str, occurred_at: datetime | None = None, shadow_decision: Any = None) -> None:
        return None

    @_of_somebody
    def clear_fact_metadata(self, *, agent_name: str, user_id: str, fact_ids: list[str] | None = None) -> None:
        return None


def _mark_key(user_id: str, agent_name: str | None, thread_id: str) -> dict[str, str]:
    memory = _memory(user_id, agent_name or DEFAULT_AGENT_BUCKET)
    return {"user_id": memory.user_id, "agent_name": memory.agent_name, "thread_id": thread_id}
