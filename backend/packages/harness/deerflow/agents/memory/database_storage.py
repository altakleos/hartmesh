"""People's memories as rows of the host's database, behind DeerMem's storage port.

``DatabaseMemoryStorage`` says what a call of the port does to the rows
(``persistence/memory_items.py``), ``PeoplesMemories`` who may, in the transaction
that does it. A clearing and an import set their time in that transaction too, so
there is no moment with the one and not the other, and ``clearings.py`` records
nothing beside it (``records_clearings``).

Order of the locks of a write, as the removal of an account takes them: the person's
account, shared; the synth, if it is about what they have with one, shared; the row of
the main chat's memory; the memory's own.

``kept_in_database`` says where people's memories are.
"""

from __future__ import annotations

import copy
import functools
import logging
import threading
import time
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import Future, wait
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, NamedTuple

from sqlalchemy import delete, func, select, type_coerce
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from deerflow.agents.memory import database_pool, memory_files
from deerflow.agents.memory.backends.deermem.deermem.core.choose import ByUse, Stored
from deerflow.agents.memory.backends.deermem.deermem.core.paths import DEFAULT_AGENT_BUCKET, validate_agent_name
from deerflow.agents.memory.backends.deermem.deermem.core.relevance import cutter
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
from deerflow.agents.memory.database_pool import WAIT_SECONDS, MemoryPool, MemoryUnavailable, give_back, pool_of
from deerflow.agents.memory.item_storage import ItemStorage, at_its_turn
from deerflow.agents.memory.manager import OTHERS, OWN, OWN_MEMORY_ONLY_KEY, MemoryManagerError, MemoryNotTheirs, MemoryReader, PersonMemoryName, Readable, reads_others
from deerflow.agents.memory.pages import Entry, MemoryPage, cut, mark_of, searched
from deerflow.config.database_config import DatabaseConfig
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence import memory_items, memory_uses, memory_words
from deerflow.persistence.clock import UtcDateTime
from deerflow.persistence.engine import bring_schema_up_to_date
from deerflow.persistence.memory_clearings import WHOLE, MemoryClearingPendingRow, MemoryClearingRow, memory_name, read_now
from deerflow.persistence.memory_item_fields import Origin, for_person, for_run
from deerflow.persistence.memory_items import Held, Memory, PersonMemoryMarkRow, of_person
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.beginning import beginning_of
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow
from deerflow.utils.messages import SENDER_KIND_KEY, SENDER_KIND_PERSON

if TYPE_CHECKING:
    from deerflow.agents.memory.with_synth_storage import WithSynthStorage

logger = logging.getLogger(__name__)

# A use is a hint for later: its note gives up its place in the pool after this.
_USE_SECONDS = 0.5
# Between an item's id and the name of the memory it is in; no id and no agent's name has this sign.
_IN = "@"
# A mark holds a message's id, which its sender can choose. A longer one is not kept.
_MARK_CHARS = 1024


def kept_in_database(memory: MemoryConfig, database: DatabaseConfig) -> bool:
    """Whether DeerMem's storage for people is the database; otherwise it is files.

    The settings alone say so. A database that cannot be opened is an error, never a reason for files.
    """
    from deerflow.agent_instances.memory import _settings_keep_instance_memory

    return database.backend in ("sqlite", "postgres") and _settings_keep_instance_memory(memory)


def embedding_settings(memory: MemoryConfig, database: DatabaseConfig | None):
    """Use only the installed database backend. Never discover plugins or open files for a prompt."""
    if not memory.enabled or not (raw := memory.backend_config.get("embedding")):
        return None
    from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
    from deerflow.agents.memory.backends.deermem.deermem.config import EmbeddingConfig
    from deerflow.agents.memory.manager import _resolve_manager_class

    if database is None or not kept_in_database(memory, database):
        return None
    try:
        if memory.manager_class != "deermem" and _resolve_manager_class(memory.manager_class, allow_discovery=False) is not DeerMem:
            return None
        return EmbeddingConfig.model_validate(raw)
    except ValueError:
        # A bad replacement must never fall back to the previous address.
        return None


def live_embedding_settings():
    from deerflow.config.app_config import peek_loaded_app_config

    app = peek_loaded_app_config(use_runtime_override=False)
    return embedding_settings(app.memory, app.database) if app is not None else None


def storage_hook(memory: MemoryConfig) -> dict[str, Any]:
    """The host hook that gives the default backend this storage; empty where people's memories are in files."""
    from deerflow.config.app_config import get_app_config

    try:
        database = get_app_config().database
    except FileNotFoundError:
        return {}  # Standalone use with no installation settings.
    if not kept_in_database(memory, database):
        _say_files(database.backend)
        return {}
    return {"make_storage": lambda config: _storage_at(database, config)}


@functools.cache
def _say_files(backend: str) -> None:
    """Once for a process: what the settings say of the database can be read as if it held for these too."""
    if backend not in ("sqlite", "postgres"):
        logger.warning("People's memories are kept in files, because database.backend is %r", backend)


def people_in_database() -> bool:
    """For a tool that works on memory files: whether the installation's settings keep people's memories elsewhere.

    Without settings it is files. Settings that are there but cannot be read raise.
    """
    from deerflow.config.app_config import get_app_config

    try:
        config = get_app_config()
    except FileNotFoundError:
        return False
    return kept_in_database(config.memory, config.database)


def _storage_at(database: DatabaseConfig, config: Any) -> MemoryStorage:
    """The storage in this database. Nothing is asked of it yet, but its address or driver can be unusable.

    A run would end with a database's own error here. With this one it goes on without
    a memory, unless its settings say that it must have one.
    """
    try:
        return DatabaseMemoryStorage(config, pool_of(database.app_sync_sqlalchemy_url, for_storage=True), prepare=functools.partial(_prepare, database))
    except Exception as error:  # noqa: BLE001 -- whatever it is, it can hold the address and its password
        failed = type(error).__name__
    logger.warning("The database of people's memories cannot be used (%s)", failed)
    raise MemoryManagerError("The database of people's memories cannot be used")


def _prepare(database: DatabaseConfig) -> None:
    """A program without the Gateway brings the database up to date before it uses it; it moves nothing."""
    try:
        bring_schema_up_to_date(database)
    except Exception as error:  # noqa: BLE001 -- whatever it is, it can hold the address and its password
        failed = type(error).__name__
    else:
        return
    logger.warning("The database of people's memories cannot be brought up to date (%s)", failed)
    raise MemoryUnavailable("The database of people's memories cannot be used")


# --- who may ---------------------------------------------------------------------------------


class PeoplesMemories:
    """Who may. ``write`` stores, for a person whose account is not deleted; ``empty`` only takes away. Both hold the account.

    ``read`` with *user_id* refuses a deleted account too: its rows can still be there. Without, the caller asks for itself.

    The note of a use goes past this: it adds no row and waits for nobody's on PostgreSQL.
    """

    def __init__(self, pool: MemoryPool, prepare: Callable[[], None] = lambda: None) -> None:
        self.pool = pool
        # Before each transaction, on the caller's thread and outside its time limit.
        self._prepare = prepare

    def read[T](self, work: Callable[[Session], T], *, user_id: str | None = None) -> T:
        def admitted(session: Session) -> T:
            require_account(session, user_id)
            return work(session)

        self._prepare()
        return self.pool.read(work if user_id is None else admitted)

    def write[T](self, user_id: str, work: Callable[[Session], T], *, with_synth: str | None = None, seconds: float = WAIT_SECONDS) -> T:
        """Store what *work* does, with the account held, so that its deletion comes before or after.

        *with_synth* is for what the person has with that synth, and holds the synth in the same way.
        """

        def admitted(session: Session) -> T:
            require_account(session, user_id, hold=True)
            if with_synth is not None and not memory_items.hold_synth(session, with_synth):
                raise MemoryOwnerGone("Nothing more is remembered with this synth")
            return work(session)

        self._prepare()
        return self.pool.write(admitted, seconds=seconds)

    def empty[T](self, user_id: str, work: Callable[[Session], T], *, of_deleted: Callable[[Session], T]) -> T:
        """A write that only takes away. It holds the account too. The removal of a deleted one makes it as well: *of_deleted*, which leaves no new row."""

        def held(session: Session) -> T:
            return (of_deleted if _account_gone(session, user_id, hold=True) else work)(session)

        self._prepare()
        return self.pool.write(held)


def _account_gone(session: Session, user_id: str, *, hold: bool = False) -> bool:
    asked = select(UserRow.released_at).where(UserRow.id == user_id)
    return session.scalar(asked.with_for_update(read=True) if hold else asked) is not None


def require_account(session: Session, user_id: str, *, hold: bool = False) -> None:
    """Refuse a deleted account. An id without one, as where nobody signs in, has a memory."""
    if _account_gone(session, user_id, hold=hold):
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


def clear_rows(session: Session, user_id: str, agent_name: str | None) -> None:
    """After holding the account, give the cleared memories new names and remove their items together."""
    if agent_name is None:
        for row in memory_items.clear_person(session, user_id):
            row.number += 1
            _now(row, "cleared_at")
            if row.agent_name == WHOLE:
                row.files = memory_files.CLEARED_ALL
        return
    held = memory_items.lock(session, _memory(user_id, agent_name))
    held.row.number += 1
    _note_cleared(session, held)
    if held.row.files != memory_files.CLEARED_ALL:
        held.row.files = memory_files.MOVED
    memory_items.clear(session, held)


def other_memory(item_id: str) -> str | None:
    """The agent whose memory an item is in that a run found in another one than its own, ``DEFAULT_AGENT_BUCKET`` for the main chat's; ``None``: in its own."""
    return item_id.rpartition(_IN)[2] if _IN in item_id else None


def _of_somebody(method):
    """Without a ``user_id`` the call goes to the files, where installations without accounts kept theirs."""

    @functools.wraps(method)
    def call(self, *args, user_id: str | None = None, **options):
        if user_id is None:
            return getattr(self._nobodys, method.__name__)(*args, user_id=None, **options)
        return method(self, *args, user_id=user_id, **options)

    return call


class StillThere(NamedTuple):
    """An item of a conversation's copy as it is now, under the id the run knows it by."""

    id: str
    text: str
    used_at: datetime
    avoid: str


@contextmanager
def _turn(lock: threading.Lock):
    """Rank in turn to leave the loop time. If a choice stalls, the rest can choose independently."""
    held = lock.acquire(timeout=database_pool.READ_SECONDS)
    try:
        yield
    finally:
        if held:
            lock.release()


class _Batch:
    def __init__(self):
        self.size = 0
        self.started = False
        self.turn = functools.partial(_turn, threading.Lock())
        self.by_use: ByUse | None = None
        self.result: Future[Stored] = Future()


class _Starts:
    """A read begins at once. Only callers already waiting when the next read begins share it."""

    def __init__(self):
        self.turn = threading.Condition()
        self.pending: dict[tuple, _Batch] = {}

    def read(self, key: tuple, load: Callable[[float], Stored]) -> Stored:
        database_pool.require_off_loop()
        deadline = time.monotonic() + database_pool.READ_SECONDS
        with self.turn:
            batch = self.pending.get(key)
            if batch is None:
                self.pending[key] = _Batch()
                leader = True
            else:
                batch.size += 1
                if not self.turn.wait_for(lambda: self.pending.get(key) is not batch, deadline - time.monotonic()):
                    batch.size -= 1
                    raise MemoryUnavailable("The memory could not be reached")
                leader = not batch.started
                batch.started = True
        if leader:
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise MemoryUnavailable("The memory could not be reached")
                result = load(remaining)
                if batch is None or batch.size == 1:
                    return result
                batch.by_use = ByUse(result.items)
                batch.result.set_result(result)
            except BaseException as error:
                if batch is not None:
                    batch.result.set_exception(error)
                raise
            finally:
                with self.turn:
                    if self.pending.pop(key).size:
                        self.pending[key] = _Batch()
                        self.turn.notify_all()
        else:
            if not wait([batch.result], timeout=deadline - time.monotonic()).done:
                raise MemoryUnavailable("The memory could not be reached")
            if (error := batch.result.exception()) is not None:
                raise copy.copy(error)
            result = batch.result.result()
        return Stored(result.memory, result.items, result.cleared, dict(result.earlier), result.others, turn=batch.turn, by_use=batch.by_use, vectors=result.vectors)


class DatabaseMemoryStorage(ItemStorage):
    """The memories of people. A call is one transaction on the pool's threads, and its caller waits.

    ``read_by`` gives it for one reader, the person on a page or a run. Unbound, it shows no
    more than a run may see.
    """

    # Clearing and importing set their time themselves.
    records_clearings = True
    short_lived = True

    def __init__(self, config: Any, pool: MemoryPool, *, prepare: Callable[[], None] = lambda: None) -> None:
        self._config = config.in_rows()
        self._people = PeoplesMemories(pool, prepare)
        self._starts = _Starts()
        self._closed = False
        # Touches no file until it is asked. The search index is about people, so it has none.
        self._nobodys = create_storage(config.model_copy(update={"retrieval_adapter": ""}))
        self._reader = MemoryReader()
        # A run's own memory, and whether it reads the person's others too (``reads`` of the reader).
        self._own: Memory | None = None
        self._reads_others = False
        # Set in a copy for one call on an item of another memory than the run's own.
        self._item_of: Memory | None = None

    def close(self) -> None:
        self._nobodys.close()
        if not self._closed:
            self._closed = True
            give_back(self._people.pool)

    def with_synth(self, user_id: str, instance_id: str, *, changes: bool = False) -> WithSynthStorage:
        """What this person has with this synth, for them alone; to be read, and with *changes* changed or cleared."""
        from deerflow.agents.memory.with_synth_storage import WithSynthStorage

        return WithSynthStorage(self._config, self._people, user_id, instance_id, changes=changes)

    # --- what ``ItemStorage`` asks --------------------------------------------------------

    def read_by(self, reader: MemoryReader) -> DatabaseMemoryStorage:
        bound = copy.copy(self)
        bound._reader = reader
        names = [readable.name for readable in reader.reads if readable.kind == OWN and isinstance(readable.name, PersonMemoryName)]
        bound._own = _memory(names[0].user_id, names[0].agent_name) if names else None
        bound._reads_others = any(readable.kind == OTHERS for readable in reader.reads)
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
    def _finds_all(self) -> bool:
        return self._reads_others

    def _rows_to_rank(self, agent_name: str | None, user_id: str, also: Sequence[Any]) -> Sequence[Any]:
        """Check the account and read its items in the same snapshot, even with no items."""
        memory = self._allowed(user_id, agent_name)
        gone = select(UserRow.id).where(UserRow.id == user_id, UserRow.released_at.is_not(None)).exists()
        admitted = select(1).where(~gone).subquery()
        items = memory_items.all_of(memory) if self._finds_all else memory_items.where(memory)
        row = memory_items.MemoryItemRow
        asked = select(*memory_items.row_columns(), *also).select_from(admitted).outerjoin(row, items).order_by(row.n)
        rows = self._people.read(lambda session: session.execute(asked).all())
        if not rows:
            raise MemoryOwnerGone("Nothing more is remembered of this person")
        # The outer join leaves one empty row for an admitted reader with no items.
        return [] if rows[0].id is None else rows

    @property
    def _see(self) -> Callable[[Mapping[str, Any]], dict[str, Any]]:
        return for_person if self._typed else for_run

    def _actor(self, user_id: str) -> str:
        return user_id

    def _items_scope(self, agent_name: str | None, user_id: str) -> dict[str, str | None]:
        return _scope_dict(user_id, agent_name)

    def _admitted(self, work: Callable[[Session, Held], Any], agent_name: str | None, user_id: str, *, write: bool, accounts: Collection[str] = ()) -> Any:
        memory, among_all, other = self._allowed(user_id, agent_name, write=write), self._reads_others or self._typed, self._item_of is not None
        if not write:
            return self._people.read(lambda session: work(session, Held(memory, None, among_all=among_all)), user_id=user_id)

        def store(session: Session) -> Any:
            people = memory_items.hold_accounts(session, accounts)
            held = memory_items.lock(session, memory)._replace(people=people, among_all=among_all)
            if (other or self._typed and memory.agent_name) and memory_items.is_going(session, memory):
                raise KeyError(agent_name)
            _require_not_cleared(session, user_id)
            self._require_not_deleted(session, held)
            return work(session, held)

        return self._people.write(user_id, store)

    def _require_not_deleted(self, session: Session, held: Held) -> None:
        """Refuse what a run of a deleted custom agent still writes: an agent made under that name since would find it.

        Asked with the memory's row held. What counts is when the run was accepted, not when it
        started: by its record and by the message it answers, whichever is earlier. If neither is
        known, it is refused. A learning step goes by its messages (``_require_not_cleared``).

        A deletion of which nobody has said how it ended counts from when it began: what the
        agent's runs store now would outlast it.
        """
        if held.memory.agent_name == WHOLE or held.memory != self._own or _learning.get() is not None:
            return
        pending = MemoryClearingPendingRow
        of_this = (pending.user_id == held.memory.user_id, pending.agent_name == held.memory.agent_name, pending.renews)
        began = session.scalar(select(type_coerce(func.max(pending.started_at), UtcDateTime)).where(*of_this))
        deleted_at = max(filter(None, (held.row.one_cleared_at, began)), default=None)
        if deleted_at is None:
            return
        run = RunRow
        accepted = [session.scalar(select(type_coerce(run.created_at, UtcDateTime)).where(run.run_id == self._reader.run)), self._reader.asked_at]
        if min(filter(None, accepted), default=deleted_at) <= deleted_at:
            raise MemoryNotTheirs("This run changes nothing in a memory: its agent was deleted.")

    def _names(self, agent_name: str | None, user_id: str) -> Memory:
        return self._allowed(user_id, agent_name)

    def _rows(self, agent_name: str | None, user_id: str, *, whole: bool, also: Sequence[Any] = (), to_learn: bool = False) -> tuple[dict[str, Any], Sequence[Any]]:
        memory, among_all = self._allowed(user_id, agent_name), to_learn and (self._reads_others or self._typed)

        def read(session: Session) -> tuple[dict[str, Any], Sequence[Any]]:
            if _account_gone(session, user_id) or self._typed and memory.agent_name and memory_items.is_going(session, memory):
                return create_empty_memory(), []
            # A change between these reads must leave the import with the earlier revision.
            document = memory_items.document_without_items(memory_items.read_state(session, memory))
            return document, memory_items.read_rows(session, memory, whole=whole, also=also, among_all=among_all)

        return self._people.read(read)

    def _put_in_place(self, planned: memory_items.Planned, imported: Origin, revision: int, agent_name: str | None, user_id: str) -> dict[str, Any]:
        def store(session: Session, held: Held) -> dict[str, Any]:
            # A file can bring the id of one that has run out, whose row is still there.
            memory_items.drop_run_out(session, held)
            memory_items.begin_import(held, planned, at_its_turn(imported), revision)
            memory_items.write_planned(session, planned)
            if planned.differs:
                memory_items.note_change(session, held, planned.at)
                # The memory then counts as cleared. The person's others stay as they are, also with a file for the main chat's.
                _note_cleared(session, held)
            planned.trimmed.update(memory_items.keep_short(session, held))
            return memory_items.document_without_items(held.row)

        return self._admitted(store, agent_name, user_id, write=True, accounts={user_id})

    # --- what a run may read --------------------------------------------------------------
    # ``reach.readable`` says it, and what is bound here keeps to it, whatever a call names.

    def _allowed(self, user_id: str, agent_name: str | None, *, write: bool = False) -> Memory:
        """The memory a call names, or raise: a run names its own, and for one item the memory that has it."""
        memory = _memory(user_id, agent_name)
        if self._reader.reads and memory != (self._item_of or self._own):
            raise MemoryNotTheirs("This run may not use that memory.")
        if write and not self._reader.changes:
            raise MemoryNotTheirs("This run changes nothing in a memory: somebody else's message started it.")
        return memory

    def _named_by(self, memory: Memory, item: dict[str, Any]) -> dict[str, Any]:
        """Ids are unique in one memory only, so one from another memory than the run's own says which."""
        if not self._reads_others or memory == self._own:
            return item
        return {**item, "id": f"{item['id']}{_IN}{memory.agent_name or DEFAULT_AGENT_BUCKET}"}

    def _where(self, item_id: str, user_id: str, agent_name: str | None) -> tuple[DatabaseMemoryStorage, str, str | None]:
        """Who is to be asked for the item with this id, under which id, and in which agent's memory; ``KeyError`` if a run cannot have been given it."""
        item_id, named, agent = item_id.partition(_IN)
        if not named:
            return self, item_id, agent_name
        self._allowed(user_id, agent_name)
        try:
            memory = _memory(user_id, agent)
        except ValueError:
            raise KeyError(item_id) from None
        if not self._reads_others:
            raise KeyError(item_id)
        if memory == self._own:
            return self, item_id, agent_name
        there = copy.copy(self)
        there._item_of = memory
        return there, item_id, agent

    def change_item(self, item_id: str, *new: Any, agent_name: str | None = None, user_id: str, **more: Any) -> Any:
        there, item_id, agent_name = self._where(item_id, user_id, agent_name)
        return super(DatabaseMemoryStorage, there).change_item(item_id, *new, agent_name=agent_name, user_id=user_id, **more)

    def remove_item(self, item_id: str, *, agent_name: str | None = None, user_id: str, **more: Any) -> Any:
        there, item_id, agent_name = self._where(item_id, user_id, agent_name)
        return super(DatabaseMemoryStorage, there).remove_item(item_id, agent_name=agent_name, user_id=user_id, **more)

    def read_item(self, item_id: str, *, agent_name: str | None = None, user_id: str) -> dict[str, Any] | None:
        try:
            there, plain, agent_name = self._where(item_id, user_id, agent_name)
        except KeyError:
            return None
        if there is self and not (self._typed and memory_name(agent_name)):
            return super().read_item(plain, agent_name=agent_name, user_id=user_id)
        row, memory = memory_items.MemoryItemRow, there._item_of or self._allowed(user_id, agent_name)
        this = (row.agent_name == memory.agent_name, row.id.in_(memory_items.findable(plain)))
        found = self._people.read(lambda session: memory_items.read_all(session, memory, *this, whole=True), user_id=user_id)
        return self.as_shown(self._named_by(*found[0])) if found else None

    def _listed(self, agent_name: str | None, user_id: str) -> Sequence[Any]:
        return self._admitted(lambda session, held: memory_items.text_rows(session, held.memory), agent_name, user_id, write=False)

    def agent_memories(self, user_id: str) -> list[str]:
        """The custom agents with items to include in this person's account download."""
        if not self._typed:
            raise MemoryNotTheirs("An account download requires the person's own memory.")
        memory = self._allowed(user_id, None)
        agent = memory_items.MemoryItemRow.agent_name
        asked = select(agent).where(memory_items.all_of(memory), agent != WHOLE).distinct().order_by(agent)
        return self._people.read(lambda session: list(session.scalars(asked)), user_id=user_id)

    def page(self, *, before, search, limit, agent_name=None, user_id=None):
        """A person's page lists their main chat and custom agents together unless they name one."""
        if not self._typed or memory_name(agent_name) != WHOLE:
            if self._typed and self._people.read(lambda session: memory_items.is_going(session, self._allowed(user_id, agent_name)), user_id=user_id):
                return MemoryPage(limit=self._config.max_facts)
            return super().page(before=before, search=search, limit=limit, agent_name=agent_name, user_id=user_id)
        memory = self._allowed(user_id, agent_name)
        most, query = self._config.max_facts, searched(search)

        def address(row):
            return f"{row.id}{_IN}{row.agent_name}" if row.agent_name else row.id

        def read(session):
            row = memory_items.MemoryItemRow
            if query:
                return [], session.execute(select(row.n, row.id, row.agent_name, row.made_at, row.text, row.expires_at, row.by_hand).where(memory_items.all_of(memory))).all()
            return memory_items.person_page_counts(session, memory), memory_items.person_page_rows(session, memory, before=before, limit=limit + 1)

        counts, rows = self._people.read(read, user_id=user_id)
        if query:
            total = len(rows)
            lasting = Counter(row.agent_name for row in rows if row.expires_at is None)
            typed = Counter(row.agent_name for row in rows if row.expires_at is None and row.by_hand)
            full = [(agent or None, typed[agent] == number) for agent, number in sorted(lasting.items()) if number >= most]
            entries = (Entry(row.made_at, row.n, address(row), row.text) for row in rows)
            page, found, after = cut(entries, before=before, query=query, limit=limit)
            numbers = [entry.order for entry in page]
            rows = self._people.read(lambda session: memory_items.person_page_rows(session, memory, before=None, limit=limit, numbers=numbers), user_id=user_id) if numbers else []
        else:
            total = sum(number for _, number, _, _ in counts)
            full = [(agent or None, manual == kept) for agent, _, kept, manual in counts if kept >= most]
            found, more, rows = total, len(rows) > limit, rows[:limit]
            after = mark_of(rows[-1].made_at, address(rows[-1])) if more else None
        items = [self.as_shown(item) for item in memory_items.items_of(rows, whole=True)]
        return MemoryPage(items=items, found=found, total=total, limit=most, full=bool(full), only_by_hand=(None, True) in full, next=after, agents=[row.agent_name or None for row in rows], full_agents=full)

    # --- the whole memory -----------------------------------------------------------------

    @_of_somebody
    def load(self, agent_name: str | None = None, *, user_id: str) -> dict[str, Any]:
        if agent_name is None:
            # What the memories of a person share are summaries, and there are none here.
            return create_empty_memory()
        document, items = self._read(agent_name, user_id, whole=False)
        return {**document, "facts": items}

    @_of_somebody
    def reload(self, agent_name: str | None = None, *, user_id: str) -> dict[str, Any]:
        return self.load(agent_name, user_id=user_id)

    @_of_somebody
    def get_fact(self, fact_id: str, *, agent_name: str, user_id: str) -> dict[str, Any] | None:
        """One item, for somebody who is about to change it."""
        memory = _memory(user_id, agent_name)

        return self._people.read(lambda session: next(iter(memory_items.read_items(session, memory, [fact_id])), None), user_id=user_id)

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
        revisions = {str(fact.get("id")): fact.get("revision") for fact in change_set.get("upserts") or []} | (change_set.get("upsertRevisions") or {})

        def store(session: Session, held: Held) -> dict[str, Any]:
            stored = memory_items.apply_changes(
                session,
                held,
                {**change_set, "upsertRevisions": revisions},
                scope=self._items_scope(agent_name, user_id),
                expected_revision=held.row.revision if expected_manifest_revision is None else expected_manifest_revision,
                rebase=allow_manifest_rebase,
            )
            return {
                "complete": False,
                "version": DOCUMENT_VERSION,
                "revision": held.row.revision,
                "lastUpdated": held.row.changed_at.isoformat() if held.row.changed_at else "",
                "upsertedFacts": stored,
                "deletedFactIds": [str(key) for key in change_set.get("deletes") or []],
            }

        return self._admitted(store, agent_name, user_id, write=True)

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
            clear_rows(session, user_id, agent_name)
            return memory_items.read_document(session, memory)

        return self._cleared(user_id, clear, agent_name)

    @_of_somebody
    def clear_all(self, *, user_id: str) -> dict[str, Any]:
        """Forget everything of this person's, what they have with a synth included."""

        def clear(session: Session) -> dict[str, Any]:
            clear_rows(session, user_id, None)
            return memory_items.read_document(session, of_person(user_id))

        return self._cleared(user_id, clear)

    def _cleared(self, user_id: str, clear: Callable[[Session], dict[str, Any]], agent_name: str | None = None) -> dict[str, Any]:
        def of_deleted(session: Session) -> dict[str, Any]:
            memory_items.forget_person(session, user_id, agent_name=agent_name)
            return create_empty_memory()

        document = self._people.empty(user_id, clear, of_deleted=of_deleted)
        self._people.pool.checkpoint()
        # Those that could not be moved, and those that are still to be.
        memory_files.remove(self._config, user_id, agent_name)
        return document

    @_of_somebody
    def settle_writes(self, *, user_id: str) -> None:
        # Every write into a memory of this person's holds the main chat's row until it is stored.
        # Into a deleted account's nothing is written any more.
        self._people.empty(user_id, lambda session: memory_items.lock(session, of_person(user_id)) and None, of_deleted=lambda _session: None)

    # --- learning ------------------------------------------------------------------------

    def branched_at(self, thread_id: str) -> datetime | None:
        """When this conversation was made, if it is a branch: what was said before then is learned where it was said."""
        thread = ThreadMetaRow
        made = self._people.read(lambda session: session.scalar(select(thread.created_at).where(thread.thread_id == thread_id, thread.began_as == "branch")))
        return made and beginning_of(None, made)

    def _learner(self, user_id: str, agent_name: str | None) -> DatabaseMemoryStorage:
        """This storage for the step that learns into one memory of the person's.

        It works later than the run that handed the conversation over, and unbound. The messages
        say if that run read its own memory only (``reach``), and the last one who it answered.
        """
        _agent, messages = _learning.get() or (None, ())
        last = next((message.additional_kwargs for message in reversed(messages) if message.type == "human"), {})
        own = PersonMemoryName(user_id, agent_name)
        own_only = any(message.additional_kwargs.get(OWN_MEMORY_ONLY_KEY) for message in messages[-1:]) or not reads_others(last.get(SENDER_KIND_KEY, SENDER_KIND_PERSON))
        others = () if own_only else (Readable(OTHERS, own),)
        return self.read_by(MemoryReader(reads=(Readable(OWN, own), *others)))

    def items_to_learn(self, *, agent_name: str | None = None, user_id: str) -> tuple[dict[str, Any], list[Any]]:
        return super(DatabaseMemoryStorage, self._learner(user_id, agent_name)).items_to_learn(agent_name=agent_name, user_id=user_id)

    def learn(self, lesson: Any, *, thread_id: str | None, agent_name: str | None = None, user_id: str) -> Any:
        return super(DatabaseMemoryStorage, self._learner(user_id, agent_name)).learn(lesson, thread_id=thread_id, agent_name=agent_name, user_id=user_id)

    def _placed(self, held: Held, item_id: str) -> tuple[Memory, str]:
        item_id, named, agent = item_id.partition(_IN)
        return (_memory(held.memory.user_id, agent) if named else held.memory), item_id

    def before_extraction(self, user_id: str | None = None) -> None:
        if user_id is None:
            return self._nobodys.before_extraction(None)
        self._people.read(lambda _session: None, user_id=user_id)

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

    def _store_words(self, agent_name: str | None, user_id: str) -> None:
        self._store_words_of(_memory(user_id, agent_name))

    def _store_words_of(self, memory: Memory) -> None:
        pool = self._people.pool
        memory_words.store_behind(pool, memory, lambda work, *, write: pool.write(work) if write else pool.read(work))

    def _want_words(self, rows: Sequence[Any], agent_name: str | None, user_id: str) -> None:
        """Each memory asks for its own; *rows* can be of several."""
        by, memory = cutter(), _memory(user_id, agent_name)
        for agent in sorted({row.agent_name for row in rows if row.cutter != by}):
            self._store_words_of(memory._replace(agent_name=agent))

    def _known_by(self, row: Any) -> str:
        """The id a run knows this row's item by, as ``_named_by`` gives it."""
        return row.id if self._own is None or row.agent_name == self._own.agent_name else f"{row.id}{_IN}{row.agent_name or DEFAULT_AGENT_BUCKET}"

    def to_choose(self, *, agent_name: str | None = None, user_id: str, earlier: bool = False, model: str | None = None) -> Stored:
        """The items a run's choice is made from: of all memories it reads, by one statement."""
        memory, among_all = self._allowed(user_id, agent_name), self._reads_others
        self._people._prepare()

        def read(session: Session):
            cleared = _cleared_mark(session, user_id, agent_name)
            statement = memory_items.to_choose(memory, earlier=earlier, among_all=among_all, model=model)
            return cleared, session.execute(statement).all() if model else session.scalar(statement)

        def load(seconds: float) -> Stored:
            cleared, found = self._people.pool.read(read, seconds=seconds)
            key = (lambda row: (row.agent_name, self._known_by(row))) if among_all else None
            return self._stored(memory.agent_name, found, cleared, earlier=earlier, agent_name=agent_name, user_id=user_id, key=key)

        return self._starts.read((user_id, memory, self._own, self._reader.reads, self._reader.person, self._reader.changes, earlier, model, memory_items._AS_OF.get()), load)

    def look_at_copy(self, ids: Collection[str], *, agent_name: str | None = None, user_id: str) -> tuple[str, Sequence[StillThere]]:
        """The mark of the last clearing, and those of *ids* that this run still finds and that have not run out.

        Of another memory only its items count: once it is cleared or its agent deleted, they are gone.
        """
        memory, known = self._allowed(user_id, agent_name), frozenset(ids)
        parts = [id_.partition(_IN) for id_ in known]
        agents = {memory_name(agent) if named else memory.agent_name for _id, named, agent in parts} if self._reads_others else set()
        asked = memory_items.still_there(memory, {plain for plain, _named, _agent in parts}, now=datetime.now(UTC), agents=None if agents <= {memory.agent_name} else agents)
        cleared, rows = self._people.read(lambda session: (_cleared_mark(session, user_id, agent_name), session.execute(asked).all() if known else []))
        found = (StillThere(self._known_by(row), row.text, row.used_at, row.avoid) for row in rows)
        return cleared, [item for item in found if item.id in known]

    def note_given(self, used: Mapping[str, datetime], *, agent_name: str | None = None, user_id: str) -> None:
        """Count that a run was given items, each with the time of its last use. Within a day that says nothing new."""
        now = datetime.now(UTC)
        self._note_use([id_ for id_, used_at in used.items() if used_at < now - memory_items.USED_AGAIN_AFTER], agent_name, user_id, now, always=False)

    # --- use -----------------------------------------------------------------------------

    @_of_somebody
    def record_fact_accesses(self, fact_ids: list[str], *, agent_name: str, user_id: str, accessed_at: datetime | None = None) -> None:
        self._note_use(fact_ids, agent_name, user_id, accessed_at or datetime.now(UTC), always=True)

    def _note_use(self, ids: Collection[str], agent_name: str | None, user_id: str, at: datetime, *, always: bool) -> None:
        """Count a use of each item in its memory. Handed to a thread of its own, so that whoever found the items does not wait."""
        if not ids or not self._reader.changes:
            return
        used: dict[Memory, set[str]] = {}
        for id_ in ids:
            there, plain, agent = self._where(id_, user_id, agent_name)
            used.setdefault(there._allowed(user_id, agent), set()).add(plain)
        pool = self._people.pool

        def note(session: Session) -> None:
            for memory, plain in used.items():
                memory_items.count_use(session, memory, plain, at=at, always=always)

        # It only touches rows that are there, so nobody has to ask whose account that is.
        memory_uses.NOTES.put(lambda: pool.write(note, seconds=_USE_SECONDS))

    get_fact_usage = _of_somebody(ItemStorage.get_fact_usage)
    record_capacity_eviction = _of_somebody(ItemStorage.record_capacity_eviction)

    @_of_somebody
    def clear_fact_metadata(self, *, agent_name: str, user_id: str, fact_ids: list[str] | None = None) -> None:
        # An item's row holds its use and goes with it.
        return None


def _mark_key(user_id: str, agent_name: str | None, thread_id: str) -> dict[str, str]:
    memory = _memory(user_id, agent_name or DEFAULT_AGENT_BUCKET)
    return {"user_id": memory.user_id, "agent_name": memory.agent_name, "thread_id": thread_id}
