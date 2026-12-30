"""The items of memories, one row each: a person's, a synth's, and a person's with a synth.

Three columns say whose an item is, ``''`` where one does not apply, so that no
kind's condition can match another's: ``of_bot``, ``of_person``, ``of_person_with``.
The memory itself has the row it had before, with its revision:
``memory_clearings`` for a person's, ``agent_instance_memory`` for a synth's.

These are plain functions on the session of a caller, who has admitted it and ends
its transaction. ``lock`` comes before a write and holds the memory's row, so that
writers of one memory take turns; readers and ``count_use`` don't wait for them.
A change writes the rows of the items that differ and the memory's, no other.

Order of all locks: the synth's home, the conversation, the account, the synth,
``memory_clearings`` with the main chat's row first, ``agent_instance_memory``, the
items by ``n``. Whoever holds a memory's row may write its items in any order; who
deletes those of several memories holds their rows and takes the items ``in_order``.
The items go with their synth (``forget_synths``) and their account
(``app/gateway/account_data/register.py``).

``apply_changes`` stores what the memory contract sends, which never says where an item
comes from. ``add_item``, ``change_item`` and ``remove_item`` are for whoever knows that:
they keep the text an item had before, and hold the rules of who may change which item.
``memory_item_fields.py`` has the fields and who sees them.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from functools import partial
from types import MappingProxyType, SimpleNamespace
from typing import Any, NamedTuple

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    ColumnElement,
    Double,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    Select,
    String,
    Text,
    and_,
    case,
    cast,
    delete,
    event,
    exists,
    false,
    func,
    insert,
    null,
    or_,
    select,
    text,
    type_coerce,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Mapped, Session, mapped_column
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.sql import bindparam, tuple_
from sqlalchemy.sql.functions import FunctionElement

from deerflow.config.paths import make_safe_user_id
from deerflow.persistence.agent_instances.model import AgentInstanceRow, AgentMemoryRow
from deerflow.persistence.base import Base
from deerflow.persistence.clock import UtcDateTime
from deerflow.persistence.memory_clearings import WHOLE, WITH_SYNTH, MemoryClearingPendingRow, MemoryClearingRow, memory_name
from deerflow.persistence.memory_item_fields import (
    BY_HAND,
    EXPIRES_AT,
    HAND,
    HOST_FIELDS,
    IMPORT,
    OLD_TEXTS,
    OTHER_ORIGINS,
    PERSON,
    SHORT_LIVED_AT_MOST,
    Origin,
    end_of_file_item,
    known_origin,
    same_text,
    stored_origin,
    texts_of_file,
    without_person,
)
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import DEFAULT_USER_ID
from deerflow.utils.storable_text import without_nul

MAX_TEXT_BYTES = 64 * 1024
# Of everything in an item but its text, as JSON.
MAX_REST_BYTES = 64 * 1024
MAX_ID_CHARS = 255
# In one memory's row: the latest notes of what was dropped to make room.
NOTES_OF_DROPPED = 200
# One save drops at most this many items more than it adds, so that a limit set too low by mistake costs little.
DROPPED_BEYOND_ADDED = 10
# A use is noted again only when the last one is older than this.
USED_AGAIN_AFTER = timedelta(days=1)
# More ids than this are looked for by reading the whole memory.
_BY_ID = 500
# Earlier than any message, and a time that both databases and every clock's zone can hold.
_LONG_AGO = "1970-01-01T00:00:00+00:00"
# How many items ``take_out_person`` looks at in one transaction.
_NAMING_AT_ONCE = 200

# How many characters one change cuts into words itself, some milliseconds of an event loop.
CUT_AT_ONCE = 4000
# With more items a memory is read for a conversation without the locks of a synth.
LARGE = 1000
# How many items get words in one transaction when they are made later.
WORDS_AT_ONCE = 100

# What became of one item: stored; its text was there already; it went into another with the
# same text; removed; held against whoever wanted to change it; no room for it.
STORED, THERE, MERGED, REMOVED, REFUSED, FULL = "stored", "there", "merged", "removed", "refused", "full"


class MemoryItemRow(Base):
    __tablename__ = "memory_items"
    __table_args__ = (
        Index("ux_memory_items_id", "instance_id", "user_id", "agent_name", "id", unique=True),
        Index("ix_memory_items_same", "instance_id", "user_id", "agent_name", "same"),
        # The person first: this one also finds all items of a person, those above all of a synth.
        Index("ix_memory_items_made", "user_id", "instance_id", "agent_name", "made_at"),
    )

    # In the order the items were added; decides between equal times.
    n: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    instance_id: Mapped[str] = mapped_column(String(32))
    user_id: Mapped[str] = mapped_column(String(255))
    agent_name: Mapped[str] = mapped_column(String(255))
    id: Mapped[str] = mapped_column(String(MAX_ID_CHARS))
    text: Mapped[str] = mapped_column(Text)
    # The different words of the text, as private as it is, and what cut them (``relevance.cutter``); '' as long as nothing has.
    # Whoever changes a text writes both or empties them (``_with_words``).
    words: Mapped[str] = mapped_column(Text, default="", server_default="")
    cutter: Mapped[str] = mapped_column(String(16), default="", server_default="")
    # ``same_text``: equal for texts that count as one.
    same: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Double)
    revision: Mapped[int] = mapped_column(Integer)
    made_at: Mapped[datetime] = mapped_column(UtcDateTime)
    # Without an index, so that noting a use stays cheap.
    used_at: Mapped[datetime] = mapped_column(UtcDateTime)
    # A person wrote or corrected this item on a page. It stays so whoever changes the text later.
    by_hand: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Only what a person says after this may change the item.
    held_since: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    review_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    # The end of a short-lived item; None: a lasting one.
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    # Earlier texts that are no longer true.
    earlier: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # Every other field of the item, word for word.
    data: Mapped[dict] = mapped_column(JSON)


class MemoryItemVectorRow(Base):
    """Private to the current text. An empty vector records a refusal for that model."""

    __tablename__ = "memory_item_vectors"

    n: Mapped[int] = mapped_column(ForeignKey("memory_items.n", ondelete="CASCADE"), primary_key=True, autoincrement=False)
    model: Mapped[str] = mapped_column(String(255))
    vector: Mapped[bytes] = mapped_column(LargeBinary)


class PersonMemoryMarkRow(Base):
    """How far a person's memory has learned a conversation; for a synth's see ``AgentMemoryMarkRow``."""

    __tablename__ = "person_memory_marks"
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "agent_name", "thread_id", name="pk_person_memory_marks"),
        Index("ix_person_memory_marks_thread", "thread_id"),
    )

    user_id: Mapped[str] = mapped_column(String(255))
    agent_name: Mapped[str] = mapped_column(String(255))
    thread_id: Mapped[str] = mapped_column(String(64))
    mark: Mapped[list] = mapped_column(JSON)
    handed_at: Mapped[datetime] = mapped_column(UtcDateTime)


class Memory(NamedTuple):
    """One memory, as the columns of its items name it. Made by the functions below."""

    instance_id: str
    user_id: str
    agent_name: str


class Held(NamedTuple):
    """A memory whose row is locked until the transaction ends."""

    memory: Memory
    row: MemoryClearingRow | AgentMemoryRow
    # The accounts this transaction holds (``hold_accounts``). No other person is written into an item.
    people: Mapping[str, str | None] = MappingProxyType({})
    # A text counts as there if any memory of this person has it (``all_of``).
    among_all: bool = False
    # How many characters a change of many steps may still cut into words, in all of them together; ``None``: each step ``CUT_AT_ONCE``.
    cuts: list[int] | None = None
    # What ``is_large`` says; only the binding of a synth's memory asks.
    large: bool = False

    def for_many_steps(self) -> Held:
        return self._replace(cuts=[CUT_AT_ONCE])


class Done(NamedTuple):
    """What became of one item. *id*: the one it is about now, after a merge the one that stays. *dropped*: what went to make room."""

    outcome: str
    id: str | None
    dropped: tuple[str, ...] = ()


class DoneElsewhere(Done):
    """The item it is about now is in this other *memory* of the person's, not in the one that was held."""

    memory: Memory

    @classmethod
    def of(cls, held: Held, outcome: str, row: MemoryItemRow) -> Done:
        if _of(row) == held.memory:
            return Done(outcome, row.id)
        done = cls(outcome, row.id)
        done.memory = _of(row)
        return done


class Room(NamedTuple):
    """*dropped*: the ids that went. *without*: how many of the new items there is no room for, because nothing else may go."""

    dropped: tuple[str, ...]
    without: int


def of_bot(instance_id: str) -> Memory:
    if not instance_id:
        raise ValueError("A synth's memory needs the synth")
    return Memory(instance_id, "", "")


def of_person(user_id: str, agent_name: str | None = None) -> Memory:
    """The memory of the person's main chat, or of one of their custom agents."""
    return Memory("", make_safe_user_id(user_id), memory_name(agent_name))


def of_person_with(user_id: str, instance_id: str) -> Memory:
    """What one person and one synth have between them; it is the person's."""
    if not instance_id:
        raise ValueError("A memory with a synth needs the synth")
    return Memory(instance_id, make_safe_user_id(user_id), "")


def _rows_in(memory: Memory) -> ColumnElement[bool]:
    """Every row of this memory, also of an item that has run out."""
    row = MemoryItemRow
    return and_(row.instance_id == memory.instance_id, row.user_id == memory.user_id, row.agent_name == memory.agent_name)


#: The moment by which a learning round says what has run out; None: now.
_AS_OF: ContextVar[datetime | None] = ContextVar("memory_items_as_of", default=None)


@contextmanager
def as_of(moment: datetime | None) -> Iterator[None]:
    """Within, what had not run out at *moment* is there, also if it has since. ``None``: the moment of entering."""
    token = _AS_OF.set(moment or _now())
    try:
        yield
    finally:
        _AS_OF.reset(token)


def _run_out_by() -> datetime:
    return _AS_OF.get() or _now()


def _not_run_out(now: datetime) -> ColumnElement[bool]:
    return or_(MemoryItemRow.expires_at.is_(None), MemoryItemRow.expires_at > now)


def where(memory: Memory) -> ColumnElement[bool]:
    """The items of this memory and of no other. A short-lived one that has run out is none any more."""
    return and_(_rows_in(memory), _not_run_out(_run_out_by()))


def takes_short_lived(memory: Memory) -> bool:
    """Only a person's own memories keep items for a time."""
    return bool(memory.user_id) and not memory.instance_id


def all_of(memory: Memory) -> ColumnElement[bool]:
    """The items of every memory of the person whose *memory* this is: the main chat's and each custom agent's.

    Never what they have with a synth, nor those of an agent that is being deleted.
    """
    if memory.instance_id or not memory.user_id:
        raise ValueError("Only a person has several memories")
    row, pending = MemoryItemRow, MemoryClearingPendingRow
    going = select(pending.agent_name).where(pending.user_id == memory.user_id)
    return and_(row.instance_id == "", row.user_id == memory.user_id, row.agent_name.not_in(going), _not_run_out(_run_out_by()))


def is_going(session: Session, memory: Memory) -> bool:
    """Whether the agent of this memory is being deleted, as ``all_of`` asks it."""
    pending = MemoryClearingPendingRow
    return session.scalar(select(pending.token).where(pending.user_id == memory.user_id, pending.agent_name == memory.agent_name).limit(1)) is not None


def _of(row: Any) -> Memory:
    """The memory an item is in."""
    return Memory(row.instance_id, row.user_id, row.agent_name)


def _now() -> datetime:
    return datetime.now(UTC)


# --- the memory's own row ----------------------------------------------------------------


def _named(memory: Memory) -> str:
    """What ``memory_clearings`` calls a memory of a person's."""
    return WITH_SYNTH + memory.instance_id if memory.instance_id else memory.agent_name


def _hold_writer(session: Session) -> None:
    if session.get_bind().dialect.name == "sqlite":
        # A write that changes nothing: SQLite has one writer, and from here on it is this one.
        session.execute(text("UPDATE memory_items SET revision = revision WHERE 0"))


def _rows_of(session: Session, user_id: str, *only: ColumnElement[bool]) -> list[MemoryClearingRow]:
    """These rows of a person's, locked by name, which takes the main chat's first."""
    row = MemoryClearingRow
    return list(session.scalars(select(row).where(row.user_id == user_id, *only).order_by(row.agent_name).with_for_update().execution_options(populate_existing=True)))


def _add_row(session: Session, user_id: str, agent_name: str, *, cleared_at: datetime | None = None) -> None:
    insert_new = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    session.execute(insert_new(MemoryClearingRow).values(user_id=user_id, agent_name=agent_name, cleared_at=cleared_at).on_conflict_do_nothing(index_elements=["user_id", "agent_name"]))


def lock(session: Session, memory: Memory) -> Held:
    """Hold the memory's row, read anew, until the transaction ends.

    A person's is made if it is missing. Whoever adds one holds the main chat's row,
    so that nobody who changes all rows of the person misses it. A synth's was made
    when it was admitted.
    """
    _hold_writer(session)
    if not memory.user_id:
        row = session.scalar(select(AgentMemoryRow).where(AgentMemoryRow.instance_id == memory.instance_id).with_for_update().execution_options(populate_existing=True))
        if row is None:
            raise LookupError("This synth has no memory")
        return Held(memory, row)
    name = _named(memory)
    # With a synth it is locked alone: others of the person's need not wait for it.
    wanted = {name} if memory.instance_id else {WHOLE, name}
    found = _rows_of(session, memory.user_id, MemoryClearingRow.agent_name.in_(wanted))
    if len(found) < len(wanted):
        _add_row(session, memory.user_id, WHOLE)
        [main] = _rows_of(session, memory.user_id, MemoryClearingRow.agent_name == WHOLE)
        if name != WHOLE:
            # One with a synth is asked by its own row alone, so that row has to know that everything was cleared before.
            _add_row(session, memory.user_id, name, cleared_at=main.cleared_at if memory.instance_id else None)
        found = _rows_of(session, memory.user_id, MemoryClearingRow.agent_name.in_(wanted))
    return Held(memory, next(row for row in found if row.agent_name == name))


def deletions_of(session: Session, held: Held) -> MemoryClearingRow | AgentMemoryRow:
    """The row that says when an item was last deleted: one for all of a person's memories, the main chat's, which ``lock`` holds with each."""
    memory = held.memory
    if not memory.user_id or memory.instance_id or memory.agent_name == WHOLE:
        return held.row
    return session.get_one(MemoryClearingRow, (memory.user_id, WHOLE))


def hold_accounts(session: Session, ids: Iterable[str]) -> dict[str, str | None]:
    """Hold these accounts until the transaction ends, so that none is deleted meanwhile; those that still exist, with their names.

    Before the synth's row and any memory's. Whoever isn't in the answer must not be
    written into an item. The one identity that has no account is there without a name.
    """
    ids, row = sorted(set(ids)), UserRow
    if not ids:
        return {}
    held = session.execute(select(row.id, row.display_name, row.email, row.released_at).where(row.id.in_(ids)).order_by(row.id).with_for_update(read=True, key_share=True)).all()
    known = {account.id for account in held}
    return {**{id_: None for id_ in ids if id_ == DEFAULT_USER_ID and id_ not in known}, **{account.id: (account.display_name or "").strip() or account.email for account in held if account.released_at is None}}


_WAKES: set[Callable[[], None]] = set()


@contextmanager
def on_save(wake: Callable[[], None]) -> Iterator[None]:
    """Wake background work after a commit here. The signal carries no data."""
    _WAKES.add(wake)
    try:
        yield
    finally:
        _WAKES.discard(wake)


def _saved(_session: Session) -> None:
    for wake in tuple(_WAKES):
        wake()


def _changed(session: Session, row: MemoryClearingRow | AgentMemoryRow, at: datetime) -> None:
    row.revision += 1
    row.changed_at = at
    session.flush()
    if _WAKES and not event.contains(session, "after_commit", _saved):
        event.listen(session, "after_commit", _saved)


# --- reading -------------------------------------------------------------------------------

_KEPT = (MemoryItemRow.id, MemoryItemRow.text, MemoryItemRow.category, MemoryItemRow.confidence, MemoryItemRow.revision, MemoryItemRow.by_hand, MemoryItemRow.expires_at, MemoryItemRow.data)
_WHOLE = (*_KEPT, MemoryItemRow.earlier, MemoryItemRow.held_since)


def _item(row: Any, data: dict[str, Any]) -> dict[str, Any]:
    item = {**data, "id": row.id, "content": row.text, "category": row.category, "confidence": row.confidence, "revision": row.revision}
    # Also those that never belong into ``data``: a file could bring any field once.
    for field in HOST_FIELDS:
        item.pop(field, None)
    if row.by_hand:
        item[BY_HAND] = True
    item.pop(EXPIRES_AT, None)
    if row.expires_at is not None:
        item[EXPIRES_AT] = row.expires_at.isoformat()
    return item


def _whole(row: Any, data: dict[str, Any], earlier: list[dict[str, Any]] | None) -> dict[str, Any]:
    """The item with the fields only the host sets. One from before they were kept says what is known of it."""
    item, origin, held = _item(row, data), stored_origin(data.get("origin")), row.held_since
    if origin is None:
        origin = known_origin(item)
        if held is None and origin["kind"] == HAND:
            held = _when(origin["at"])
    item["origin"] = origin
    others = data.get("origins")
    if others := [other for value in (others if isinstance(others, list) else ()) if (other := stored_origin(value))]:
        item["origins"] = others
    if earlier:
        item["earlier"] = earlier
    if held is not None:
        item["heldSince"] = held.isoformat()
    return item


def _found(session: Session, memory: Memory, ids: Collection[str] | None, *, whole: bool = False) -> list[tuple[int, dict[str, Any]]]:
    if ids is not None and not ids:
        return []
    some = [MemoryItemRow.id.in_(ids)] if ids is not None and len(ids) <= _BY_ID else []
    rows = session.execute(select(MemoryItemRow.n, *(_WHOLE if whole else _KEPT)).where(where(memory), *some).order_by(MemoryItemRow.n))
    return [(row.n, _whole(row, row.data, row.earlier) if whole else _item(row, row.data)) for row in rows if ids is None or row.id in ids]


def read_items(session: Session, memory: Memory, ids: Collection[str] | None = None, *, whole: bool = False) -> list[dict[str, Any]]:
    """The items as the memory contract gives them, in the order they were added; with *ids*, those of them.

    *whole* adds the ``HOST_FIELDS``, for host code. Nothing of that is shown to
    anybody but through ``for_run``, ``for_owner`` or ``for_person``.
    """
    return [item for _n, item in _found(session, memory, None if ids is None else set(ids), whole=whole)]


def every_row(memory: Memory, *, whole: bool = False, also: Sequence[Any] = (), among_all: bool = False) -> Select:
    """The statement of ``read_rows``, for a caller on an event loop, who streams it in parts."""
    return select(*row_columns(whole=whole), *also).where(all_of(memory) if among_all else where(memory)).order_by(MemoryItemRow.n)


def read_all(session: Session, memory: Memory, *which: ColumnElement[bool], whole: bool = False) -> list[tuple[Memory, dict[str, Any]]]:
    """``read_items`` over all memories of this person, by one statement, each item with the memory it is in."""
    row = MemoryItemRow
    rows = session.execute(select(row.instance_id, row.user_id, row.agent_name, *(_WHOLE if whole else _KEPT)).where(all_of(memory), *which).order_by(row.n))
    return [(_of(found), _whole(found, found.data, found.earlier) if whole else _item(found, found.data)) for found in rows]


def row_columns(*, whole: bool = False) -> tuple[Any, ...]:
    """Read JSON as text so that a worker can decode only the items it needs."""
    as_text = (MemoryItemRow.data, MemoryItemRow.earlier)
    return tuple(cast(column, Text).label(column.key) if any(column is json_column for json_column in as_text) else column for column in (_WHOLE if whole else _KEPT))


def read_rows(session: Session, memory: Memory, *, whole: bool = False, also: Sequence[Any] = (), among_all: bool = False) -> Sequence[Any]:
    """The first half of ``read_items``, for a caller whose session is on an event loop. ``items_of`` is the slow half, for a thread.

    *also*: further columns, which the caller takes from the rows itself. *among_all*: of all memories of this person (``all_of``).
    """
    return session.execute(every_row(memory, whole=whole, also=also, among_all=among_all)).all()


def items_of(rows: Sequence[Any], *, whole: bool = False) -> list[dict[str, Any]]:
    """The items in what ``read_rows`` gave, with the same *whole*. It needs no session."""
    if whole:
        return [_whole(row, json.loads(row.data), json.loads(row.earlier) if row.earlier else None) for row in rows]
    return [_item(row, json.loads(row.data)) for row in rows]


def _avoid() -> ColumnElement[str]:
    """What a correction says was wrong, or an empty text."""
    row = MemoryItemRow
    return case((row.category == "correction", func.coalesce(row.data["sourceError"].as_string(), "")), else_="").label("avoid")


def is_large(memory: Memory) -> ColumnElement[bool]:
    """Whether it takes long to read all of this memory. For a statement that is asked anyway: a small memory costs none more."""
    row = MemoryItemRow
    return exists(select(row.n).where(where(memory)).offset(LARGE).limit(1).correlate(None))


class _AllAsJson(FunctionElement):
    """All rows as one JSON text, a list for each. ``None`` or ``[]`` without any.

    SQLite's driver lets other threads run at every row it hands over. Beside one that
    computes, each row then waits some milliseconds, and thousands of rows wait for seconds.
    """

    inherit_cache = True
    type = Text()


@compiles(_AllAsJson, "sqlite")
def _all_as_json_sqlite(element: _AllAsJson, compiler: Any, **options: Any) -> str:
    return f"json_group_array(json_array({compiler.process(element.clauses, **options)}))"


@compiles(_AllAsJson, "postgresql")
def _all_as_json_postgresql(element: _AllAsJson, compiler: Any, **options: Any) -> str:
    return f"CAST(json_agg(json_build_array({compiler.process(element.clauses, **options)})) AS TEXT)"


def vector_for(model: str) -> ColumnElement:
    """Project only the vector belonging to the admitted item, in the same snapshot.

    NULL means the memory needs a full pass. A missing or refused individual
    item contributes an empty byte string and can still match by words.
    """
    item, vector = MemoryItemRow, MemoryItemVectorRow
    person, synth = MemoryClearingRow, AgentMemoryRow
    name = case((item.instance_id != "", WITH_SYNTH + item.instance_id), else_=item.agent_name)
    own = select(person.vectors_of).where(person.user_id == item.user_id, person.agent_name == name).correlate(item).scalar_subquery()
    shared = select(synth.vectors_of).where(synth.instance_id == item.instance_id).correlate(item).scalar_subquery()
    ready = case((item.user_id != "", own), else_=shared) == model
    value = select(vector.vector).where(vector.n == item.n, vector.model == model).correlate(item).scalar_subquery()
    return case((ready, func.coalesce(value, b""))).label("vector")


class ToChoose(NamedTuple):
    """What the choice looks at of an item. The times are as the database writes them: ``clock.from_text``."""

    id: str
    text: str
    category: str
    confidence: float
    used_at: str
    by_hand: bool
    made_at: str
    words: str
    cutter: str
    # What a correction says was wrong.
    avoid: str
    agent_name: str
    # The old texts, as JSON text; only where they were asked for.
    earlier: str | None = None
    user_id: str | None = None
    packed: bytes | None = None


def to_choose(memory: Memory, *, earlier: bool = False, among_all: bool = False, beside: Memory | None = None, model: str | None = None) -> Select:
    """The items a run's choice is made from, in one statement. With vectors keep the binary rows to avoid expanding them in JSON.

    Without those that have run out. With *earlier* the old texts too. *among_all*: of all
    memories of this person (``all_of``).
    """
    row = MemoryItemRow
    old = [cast(row.earlier, Text)] if earlier else []
    this = all_of(memory) if among_all else where(memory)
    if beside is not None:
        this = or_(this, where(beside))
        old = [cast(row.earlier, Text) if earlier else null(), row.user_id]
    if model:
        old = cast(row.earlier, Text) if earlier else null()
        return (
            select(row.id, row.text, row.category, row.confidence, cast(row.used_at, Text), row.by_hand, cast(row.made_at, Text), row.words, row.cutter, _avoid(), row.agent_name, old, row.user_id, vector_for(model))
            .where(this)
            .order_by(row.n)
        )
    fields = (row.id, row.text, row.category, row.confidence, row.used_at, row.by_hand, row.made_at, row.words, row.cutter, _avoid(), row.agent_name, *old)
    return select(_AllAsJson(*fields)).where(this)


def listed(found: str | Sequence[Any] | None) -> list[ToChoose]:
    """The items in the value of ``to_choose``. Not for an event loop: it takes some milliseconds."""
    fields = json.loads(found) if isinstance(found, str) else found
    return [ToChoose(*row) for row in fields or ()]


def _still_there(ids: Collection[str], now: datetime) -> ColumnElement[bool]:
    row = MemoryItemRow
    return and_(row.id.in_(ids), or_(row.expires_at.is_(None), row.expires_at > now))


def still_there(memory: Memory, ids: Collection[str], *, now: datetime, agents: Collection[str] | None = None) -> Select:
    """Those of *ids* that this memory still has and that have not run out.

    *agents*: in the memories of the person's with these names (``all_of``). Which id is of which the caller sees by the name in each row.
    """
    row = MemoryItemRow
    return select(row.id, row.text, row.used_at, row.agent_name, _avoid()).where(where(memory) if agents is None else and_(all_of(memory), row.agent_name.in_(agents)), _still_there(ids, now))


def noted_in(memory: Memory, ids: Collection[str], *, now: datetime) -> ColumnElement[bool]:
    """The items of *ids* that this memory still has and that have not run out."""
    return and_(where(memory), _still_there(ids, now))


def noted_fields() -> tuple[ColumnElement[Any], ...]:
    """What the look at a copy needs of an item."""
    row = MemoryItemRow
    return row.id, row.text, row.used_at, _avoid()


def held_by_copy(instance_id: str, ids: Collection[str], *, now: datetime) -> Select:
    """The epoch of a synth's memory and those of *ids* that it still has and that have not run out, in one statement.

    A row without an ``id`` says that none of them is left; no row at all, that the memory is gone.
    """
    there = noted_in(of_bot(instance_id), ids, now=now)
    return select(AgentMemoryRow.epoch, *noted_fields()).join_from(AgentMemoryRow, MemoryItemRow, there, isouter=True).where(AgentMemoryRow.instance_id == instance_id)


def count_items(session: Session, memory: Memory, *, among_all: bool = False) -> int:
    return session.scalar(select(func.count()).select_from(MemoryItemRow).where(all_of(memory) if among_all else where(memory)))


def document_without_items(state: Any) -> dict[str, Any]:
    """What a memory's own row says, as the contract gives it: no item and no summary. *state* is the row, its two columns or ``None``."""
    from deerflow.agents.memory.backends.deermem.deermem.core.storage import create_empty_memory

    # A memory that never changed says so with an empty time, not with the time it is read.
    document = {**create_empty_memory(), "lastUpdated": ""}
    if state is not None:
        document["revision"] = state.revision
        if state.changed_at is not None:
            document["lastUpdated"] = state.changed_at.isoformat().removesuffix("+00:00") + "Z"
    return document


def read_state(session: Session, memory: Memory) -> Any:
    """The two columns of the memory's own row that ``document_without_items`` takes.

    To be read before the items: with a change in between, they are newer than the
    revision says, and a save that rests on them is refused instead of undoing the change.
    """
    row = MemoryClearingRow if memory.user_id else AgentMemoryRow
    this = (row.user_id == memory.user_id, row.agent_name == _named(memory)) if memory.user_id else (row.instance_id == memory.instance_id,)
    return session.execute(select(row.revision, row.changed_at).where(*this)).one_or_none()


def read_document(session: Session, memory: Memory, *, whole: bool = False) -> dict[str, Any]:
    """The whole memory as the contract gives it, without a summary; *whole* as in ``read_items``."""
    return {**document_without_items(read_state(session, memory)), "facts": read_items(session, memory, whole=whole)}


# --- writing -------------------------------------------------------------------------------


def _moment(value: Any, otherwise: datetime) -> datetime:
    try:
        moment = datetime.fromisoformat(value)
        return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        return otherwise


def _columns(item: dict[str, Any], at: datetime, host: Mapping[str, Any]) -> dict[str, Any]:
    """An item as a row, apart from whose it is. *host* has its ``HOST_FIELDS``; an origin that is only derived needn't be there."""
    earlier = host.get("earlier") or None
    try:
        # As the document's check did: nothing that JSON or the database cannot hold.
        json.dumps([item, earlier], ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError("A fact holds something that cannot be stored") from error
    if len(item["id"]) > MAX_ID_CHARS or any(len(content.encode("utf-8")) > MAX_TEXT_BYTES for content in (item["content"], *(old["text"] for old in earlier or ()))):
        raise ValueError("A fact or its id is too long")
    if len(json.dumps({**item, "content": ""}, ensure_ascii=False).encode("utf-8")) > MAX_REST_BYTES:
        raise ValueError("A fact's details besides its text are too large (64 KiB at most)")
    return {
        "id": item["id"],
        "text": item["content"],
        "same": same_text(item["content"]),
        "category": item["category"],
        "confidence": item["confidence"],
        "revision": item["revision"],
        "made_at": _moment(item["createdAt"], at),
        "used_at": at,
        "by_hand": BY_HAND in item,
        "held_since": _moment(host["heldSince"], at) if host.get("heldSince") else None,
        "expires_at": _moment(item[EXPIRES_AT], at) if item.get(EXPIRES_AT) else None,
        "earlier": earlier,
        "data": {**{key: value for key, value in item.items() if key not in ("id", "content", "category", "confidence", "revision", BY_HAND, EXPIRES_AT)}, **{key: host[key] for key in ("origin", "origins") if host.get(key)}},
    }


def _with_words(rows: Iterable[dict[str, Any]], held: Held) -> None:
    """Put the words of its text into each of these rows, all of which get a new text. Every write of a text calls this.

    It may run on an event loop, so one change cuts ``CUT_AT_ONCE`` characters and loads no
    dictionary. The rows beyond that are stored without words, never with those of the
    text before; ``memory_words.py`` makes them later.
    """
    from deerflow.agents.memory.backends.deermem.deermem.core.relevance import cuts_at_once, cutter, stored_words

    left, can, by = held.cuts or [CUT_AT_ONCE], cuts_at_once(), cutter()
    for row in rows:
        now = can and len(row["text"]) <= left[0]
        left[0] -= len(row["text"]) if now else 0
        row["words"], row["cutter"] = (stored_words(row["text"]), by) if now else ("", "")


def without_words(memory: Memory, cutter: str, *, after: int = 0) -> Select:
    """The next items of this memory behind the row *after* that have no words of this cutter: ``n`` and the text."""
    row = MemoryItemRow
    return select(row.n, row.text).where(where(memory), row.cutter != cutter, row.n > after).order_by(row.n).limit(WORDS_AT_ONCE)


def store_words(session: Session, made: Mapping[int, tuple[str, str]], cutter: str) -> int:
    """Store words that were made later, in a transaction of its own: ``n`` to the text they are of and the words. How many it stored.

    Only where the row still has that text. Like ``count_use`` it passes over a row that
    somebody is writing, and changes no revision.
    """
    _hold_writer(session)
    row = MemoryItemRow
    there = session.execute(select(row.n, row.text).where(row.n.in_(made)).order_by(row.n).with_for_update(skip_locked=True)).all()
    changed = [{"n": n, "words": made[n][1], "cutter": cutter} for n, content in there if content == made[n][0]]
    if changed:
        session.execute(update(row), changed)
    return len(changed)


def _split(whole: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """A whole item as the contract's part and the host's."""
    return {key: value for key, value in whole.items() if key not in HOST_FIELDS}, {key: whole[key] for key in HOST_FIELDS if key in whole}


def _identical(one: Any, other: Any) -> bool:
    """Equal, and of the same types all through: ``True`` and ``1`` are not."""
    if type(one) is not type(other):
        return False
    if isinstance(one, dict):
        return one.keys() == other.keys() and all(_identical(value, other[key]) for key, value in one.items())
    if isinstance(one, list):
        return len(one) == len(other) and all(map(_identical, one, other))
    return one == other


def _settled(item: dict[str, Any], scope: dict[str, str | None]) -> bool:
    """Whether ``_normalize_fact``, which wrote this stored item, would leave it as it is.

    It fills in a missing time, and strips a title again that it cut at a space.
    """
    title = item.get("title")
    return item.get("scope") == scope and bool(item.get("createdAt") and item.get("updatedAt")) and isinstance(title, str) and title == title.strip() != ""


def apply_changes(
    session: Session,
    held: Held,
    changes: dict[str, Any],
    *,
    scope: dict[str, str | None],
    expected_revision: int,
    rebase: bool = False,
    take_by_hand: bool = False,
    imported: Origin | None = None,
) -> list[dict[str, Any]]:
    """Store a change set of the memory contract: one item, or a whole changed memory.

    Only the rows that differ are written, and then the memory's revision; if none
    does, nothing is. Returns what was to be stored, as it is stored now. *rebase*
    allows that other items changed since *expected_revision*. Summaries are not
    stored; a change set with any rests on the whole memory and is not rebased.

    The mark for text typed by hand is taken from the items only with
    *take_by_hand*, which is for an import of a file and for a person's own page.
    Otherwise what an item says of it counts for nothing: a new one is not, and one
    that is there stays what it is, also with another text.

    The ``HOST_FIELDS`` count for nothing either; an item that is there keeps its own.
    Only an import, which *imported* says who made and when, takes the old texts of its
    file. Its items come from it and are held from then on. In a person's memory it also
    takes when its short-lived items end; otherwise an item keeps the end it has.
    """
    from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryManifestRevisionConflict

    upserts, deletes = changes.get("upserts") or [], changes.get("deletes") or []
    if type(expected_revision) is not int or not isinstance(upserts, list) or not isinstance(deletes, list) or not all(isinstance(item, dict) for item in upserts):
        raise ValueError("Invalid fact changes")
    if held.row.revision != expected_revision and not (rebase and changes.get("summaries") is None and (upserts or deletes)):
        raise MemoryManifestRevisionConflict("The memory has changed")
    planned = _planned(
        held,
        changes,
        lambda ids: _found(session, held.memory, ids, whole=True),
        scope=scope,
        take_by_hand=take_by_hand,
        imported=imported,
    )
    write_planned(session, planned)
    if planned.differs:
        if imported is not None:
            _reset_vectors(held.row)
        _changed(session, held.row, planned.at)
    return planned.stored


class Planned(NamedTuple):
    """A change to one memory. Identify existing items by both row number and id."""

    stored: list[dict[str, Any]]
    going: list[tuple[int, str]]
    other: list[dict[str, Any]]
    new: list[dict[str, Any]]
    at: datetime
    memory: Memory
    expiring: list[tuple[int, str]]
    trimmed: set[str]
    changed_text: frozenset[int]

    @property
    def differs(self) -> bool:
        return bool(self.going or self.other or self.new)

    def parts(self, most: int) -> Iterable[Planned]:
        """The same in parts of at most this many rows, for a caller on an event loop. What goes makes room first."""
        for name in ("going", "other", "new"):
            rows = getattr(self, name)
            for start in range(0, len(rows), most):
                yield self._replace(**{"stored": [], "going": [], "other": [], "new": [], name: rows[start : start + most]})


def note_change(session: Session, held: Held, at: datetime) -> None:
    """Raise the memory's revision, after ``write_planned``."""
    _changed(session, held.row, at)


def _matches_items(session: Session, pairs: list[tuple[int, str]]) -> ColumnElement[bool]:
    key = tuple_(MemoryItemRow.n, MemoryItemRow.id)
    if session.get_bind().dialect.name != "postgresql":
        return key.in_(pairs)
    # PostgreSQL expands a list of pairs into one OR per item. Unnest the
    # two arrays side by side so even a full replacement uses one small query.
    numbers, ids = zip(*pairs, strict=True)
    ns = bindparam(None, list(numbers), type_=ARRAY(BigInteger))
    expected = select(func.unnest(ns), func.unnest(bindparam(None, list(ids), type_=ARRAY(String))))
    # Let PostgreSQL narrow each batch by primary key before checking both
    # fields. Otherwise it can compare every remaining row with every pair.
    return and_(MemoryItemRow.n == ns.any_(), key.in_(expected))


def write_planned(session: Session, planned: Planned) -> None:
    """Write these rows, and not the memory's."""
    row = MemoryItemRow
    # Expiry alone does not advance the revision. A cleanup may even have freed
    # a row number for another memory. Check unchanged items too before replying.
    if planned.expiring:
        present = session.scalar(select(func.count()).where(_rows_in(planned.memory), _matches_items(session, planned.expiring)))
        if present != len(planned.expiring):
            from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryManifestRevisionConflict

            raise MemoryManifestRevisionConflict("The memory has changed")
    if planned.going:
        session.execute(delete(row).where(_rows_in(planned.memory), _matches_items(session, planned.going)).execution_options(synchronize_session=False))
    if planned.other:
        statement = update(row).where(_rows_in(planned.memory), row.id == bindparam("expected_id")).execution_options(synchronize_session=False)
        session.execute(statement, [{**item, "expected_id": item["id"]} for item in sorted(planned.other, key=lambda item: item["n"])])
        # Lock the items by writing them first. As for the update, a recycled
        # SQLite row number alone must never identify the item.
        changed = [(item["n"], item["id"]) for item in planned.other if item["n"] in planned.changed_text]
        if changed:
            numbers = select(row.n).where(_rows_in(planned.memory), _matches_items(session, changed))
            session.execute(delete(MemoryItemVectorRow).where(MemoryItemVectorRow.n.in_(numbers)).execution_options(synchronize_session=False))
    if planned.new:
        session.execute(insert(MemoryItemRow), planned.new)


def plan_import(memory: Memory, rows: Sequence[Any], items: list[dict[str, Any]], *, scope: dict[str, str | None], imported: Origin) -> tuple[Planned, dict[int, dict[str, Any]]]:
    """What it takes to put *items*, the whole of a file, in place of the memory, whose *rows* were read with ``n``. Needs no session, and is slow for a large memory.

    Also what stays as it is, by ``n``. ``begin_import`` comes before the writing.
    """
    there = {item["id"]: (row.n, item) for row, item in zip(rows, items_of(rows, whole=True), strict=True)}
    revisions = {id_: item["revision"] for id_, (_n, item) in there.items()}
    coming = {item["id"] for item in items}
    changes = {"upserts": items, "upsertRevisions": revisions, "deletes": [id_ for id_ in there if id_ not in coming], "deleteRevisions": revisions}
    planned = _planned(Held(memory, None), changes, lambda _ids: there.values(), scope=scope, take_by_hand=True, imported=imported)
    written = {n for n, _ in planned.going} | {row["n"] for row in planned.other}
    return planned, {n: item for n, item in there.values() if n not in written}


def begin_import(held: Held, planned: Planned, imported: Origin, revision: int) -> None:
    """Refuse the plan if the memory no longer has the *revision* it was made for, and put into its rows when they were imported, and by whom if this transaction holds the account."""
    from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryManifestRevisionConflict

    if held.row.revision != revision:
        raise MemoryManifestRevisionConflict("The memory has changed")
    told, since = _told(imported, held), _when(imported.at)
    if planned.differs:
        _reset_vectors(held.row)
    for row in (*planned.other, *planned.new):
        row["data"]["origin"], row["held_since"] = told, since


def items_after(planned: Planned, staying: Mapping[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """The whole memory after an import, as ``read_items(whole=True)`` gives it."""

    def whole(row: dict[str, Any]) -> dict[str, Any]:
        return _whole(SimpleNamespace(**row), row["data"], row["earlier"])

    kept = {**staying, **{row["n"]: whole(row) for row in planned.other}}
    items = [*(kept[n] for n in sorted(kept)), *map(whole, planned.new)]
    return [item for item in items if item["id"] not in planned.trimmed] if planned.trimmed else items


def _planned(
    held: Held,
    changes: dict[str, Any],
    find: Callable[[Collection[str]], Iterable[tuple[int, dict[str, Any]]]],
    *,
    scope: dict[str, str | None],
    take_by_hand: bool,
    imported: Origin | None,
) -> Planned:
    """The rules of ``apply_changes``. *find* gives the whole items with some of these ids, each after its ``n``."""
    from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryFactRevisionConflict, _normalize_fact

    upserts, deletes = changes.get("upserts") or [], changes.get("deletes") or []
    incoming: dict[str, dict[str, Any]] = {}
    brought: dict[str, list[dict[str, Any]]] = {}
    for given in upserts:
        item = {key: value for key, value in given.items() if key not in HOST_FIELDS}
        if imported is not None:
            # A file can say anything, and an item from a time to come would be the newest for good.
            item.update({key: imported.at for key in ("createdAt", "updatedAt") if isinstance(item.get(key), str) and _when(item[key]) > _when(imported.at)})
        item["id"] = str(item.get("id") or f"fact_{uuid.uuid4().hex}")
        if "\0" in item["id"] or not item["id"].isascii():
            # ``_normalize_fact`` says the same, but PostgreSQL cannot even look for some of these.
            raise ValueError("fact.id may contain only letters, numbers, '_' and '-'")
        # PostgreSQL's text holds no NUL, which shows nowhere.
        item.update({key: without_nul(item[key]) for key in ("content", "category") if isinstance(item.get(key), str)})
        if item["id"] in incoming:
            raise ValueError("Two changes to one fact")
        incoming[item["id"]] = item
        if imported is not None:
            brought[item["id"]] = texts_of_file(given.get("earlier"))
    going = {str(key) for key in deletes}
    if len(going) < len(deletes) or going & incoming.keys():
        raise ValueError("Two changes to one fact")

    there = {item["id"]: (n, item) for n, item in find(going | incoming.keys())}
    revisions = changes.get("deleteRevisions") or {}
    for key in going:
        if key not in there or revisions.get(key) != there[key][1]["revision"]:
            raise MemoryFactRevisionConflict("A fact to delete has changed")
    revisions, at = changes.get("upsertRevisions") or {}, _now()
    as_imported = {} if imported is None else {"origin": _told(imported, held), "heldSince": imported.at}
    stored, new, other, new_text = [], [], [], []
    for key, item in incoming.items():
        n, whole = there.get(key, (None, None))
        existing, host = _split(whole) if whole else (None, {})
        expected = revisions.get(key)
        if expected != (existing and existing["revision"]):
            raise MemoryFactRevisionConflict("A fact to store has changed")
        said = item.pop(BY_HAND, None) is True
        if said if take_by_hand else existing is not None and BY_HAND in existing:
            item[BY_HAND] = True
        ends = item.pop(EXPIRES_AT, None)
        if imported is None:
            ends = existing and existing.get(EXPIRES_AT)
        else:
            ends = end_of_file_item(ends) if takes_short_lived(held.memory) else None
        if ends:
            item[EXPIRES_AT] = ends
        item["revision"] = expected or 1
        as_before = imported is None or (host.get("origin", {}).get("kind") == IMPORT and [old["same"] for old in host.get("earlier", ())] == [old["same"] for old in brought[key]])
        if existing is not None and as_before and _identical(item, existing) and _settled(existing, scope):
            stored.append(existing)
            continue
        item = _normalize_fact(item, scope=scope, existing=existing)
        stored.append(item)
        if imported is not None:
            host = {**as_imported, "earlier": brought[key]}
        elif existing is not None and same_text(item["content"]) != same_text(existing["content"]):
            # Nobody said where the other text comes from: its ``source`` is all there is.
            host = {name: value for name, value in host.items() if name not in ("origin", "origins")}
        if existing is None:
            new.append({**held.memory._asdict(), **_columns(item, at, host)})
            new_text.append(new[-1])
        elif item != existing or not as_before:
            other.append({"n": n, **_columns(item, at, host)})
            if item["content"] != existing["content"]:
                new_text.append(other[-1])
    _with_words(new_text, held)
    expiring = [(n, key) for key, (n, item) in there.items() if EXPIRES_AT in item] if held.row is None else []
    changed_text = frozenset(row["n"] for row in new_text if "n" in row)
    return Planned(stored, [(there[key][0], key) for key in going], other, new, at, held.memory, expiring, set(), changed_text)


def review_again(session: Session, memory: Memory, when: Mapping[str, datetime]) -> None:
    """Note when each of these items is up for review again. No revision changes, since no reader is shown it."""
    row = MemoryItemRow
    for at in sorted(set(when.values())):
        session.execute(update(row).where(where(memory), row.id.in_([id_ for id_, its in when.items() if its == at])).values(review_at=at).execution_options(synchronize_session=False))


# --- one item ------------------------------------------------------------------------------


def _told(origin: Origin, held: Held) -> dict[str, Any]:
    """An origin as it is stored: with the person only while this transaction holds the account, under the name it has now."""
    said = origin.to_json()
    said.pop("by", None)
    if origin.by_id in held.people:
        said["by"] = {"id": origin.by_id, "name": held.people[origin.by_id]}
    return said


def _when(value: Any) -> datetime:
    return _moment(value, datetime.min.replace(tzinfo=UTC))


def _newer(origin: Origin, than: Mapping[str, Any]) -> bool:
    return _when(origin.at) > _when(than["at"])


def _holds(origin: Origin, learned: bool) -> bool:
    """Whether learning may change a text from there only for a person's later message."""
    return not learned or origin.kind == PERSON


def _held_from(origin: Origin) -> str:
    """Since when a text from there is held. What was said at an unknown time is held against all but a person whose time is known."""
    return origin.at or _LONG_AGO


def _from_there(origin: Origin, held: Held, *, learned: bool) -> dict[str, Any]:
    """What the host keeps of a new item: where it comes from, and since when it is held."""
    return {"origin": _told(origin, held), **({"heldSince": _held_from(origin)} if _holds(origin, learned) else {})}


def _held_against(whole: Mapping[str, Any], origin: Origin, *, restates: bool = False) -> bool:
    """Whether the step that learns must leave this item as it is."""
    if origin.kind == PERSON:
        return "heldSince" in whole and _when(origin.at) <= _when(whole["heldSince"])
    return restates or "heldSince" in whole


def findable(item_id: str) -> set[str]:
    """This id, to look for; none if no item can have it: PostgreSQL cannot even look for some of those."""
    return {item_id} if item_id.isascii() and "\0" not in item_id else set()


def _one(session: Session, memory: Memory, *which: ColumnElement[bool]) -> MemoryItemRow | None:
    row = MemoryItemRow
    return session.scalars(select(row).where(where(memory), *which).order_by(row.n).limit(1).execution_options(populate_existing=True)).first()


def _named_one(session: Session, memory: Memory, item_id: str, revision: int | None) -> MemoryItemRow:
    from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryFactRevisionConflict

    row = _one(session, memory, MemoryItemRow.id == item_id) if findable(item_id) else None
    if row is None:
        raise KeyError(item_id)
    if revision is not None and row.revision != revision:
        raise MemoryFactRevisionConflict("The fact has changed")
    return row


def _saying(session: Session, held: Held, key: str, *which: ColumnElement[bool]) -> MemoryItemRow | None:
    """An item with this ``same_text``, of this memory or, *among_all*, of the person's others; this memory's first."""
    if not held.among_all:
        return _one(session, held.memory, MemoryItemRow.same == key, *which)
    row = MemoryItemRow
    asked = select(row).where(row.same == key, all_of(held.memory), *which).order_by(row.agent_name != held.memory.agent_name, row.n).limit(1)
    return session.scalars(asked.execution_options(populate_existing=True)).first()


def _where_it_is(session: Session, held: Held, row: MemoryItemRow, scope: dict[str, str | None]) -> tuple[Held, dict[str, str | None]]:
    """The memory of an item that ``_saying`` found, held as well, and the scope its items have.

    Whoever writes to a memory of a person's holds the main chat's row, so two never wait for each other.
    """
    if _of(row) == held.memory:
        return held, scope
    return held._replace(memory=_of(row), row=lock(session, _of(row)).row), row.data.get("scope") or scope


def once_said(session: Session, held: Held, same: str) -> MemoryItemRow | None:
    """The first item one of whose old texts has this ``same_text``, looked for as in ``_saying``."""
    row = MemoryItemRow
    # The hash is in the stored JSON of the item that once said this.
    asked = select(row).where(all_of(held.memory) if held.among_all else where(held.memory), cast(row.earlier, Text).contains(same)).order_by(row.agent_name != held.memory.agent_name, row.n)
    found = session.scalars(asked.execution_options(populate_existing=True)).all()
    return next((row for row in found if any(old["same"] == same for old in row.earlier)), None)


def _clean(content: str) -> str:
    content = without_nul(content).strip()
    if not content:
        raise ValueError("content")
    return content


def _old_texts(*texts: Mapping[str, Any], without: str) -> list[dict[str, Any]]:
    """The last of these, which come in the order they were replaced; none twice, and not the one that is true (again).

    Those that only learning from a reply replaced (``free``) go first, so that replies cannot push out what a person corrected.
    """
    latest: dict[str, dict[str, Any]] = {}
    for old in texts:
        before = latest.pop(old["same"], old)
        latest[old["same"]] = {key: value for key, value in old.items() if key != "free" or "free" in before}
    latest.pop(without, None)
    kept = list(latest.values())
    going = sorted(range(len(kept)), key=lambda place: "free" not in kept[place])[: max(len(kept) - OLD_TEXTS, 0)]
    return [old for place, old in enumerate(kept) if place not in going]


def _replaced(whole: Mapping[str, Any], changed: dict[str, Any], *, free: bool = False) -> dict[str, Any]:
    """The text an item has now, as one of its old ones. *free*: whoever changes it holds nothing (``_holds``)."""
    old = {"text": whole["content"], "same": same_text(whole["content"]), "origin": whole["origin"], "changed": changed, **({"free": True} if free else {})}
    return {**old, "origins": whole["origins"]} if whole.get("origins") else old


def _source_of(origin: Origin, learned: bool) -> str:
    """What the contract says of it. The step that learns takes ``manual`` for somebody's own act."""
    return (origin.thread or "unknown") if learned else "manual"


def _store_one(session: Session, held: Held, row: MemoryItemRow | None, item: dict[str, Any], host: Mapping[str, Any], *, scope: dict[str, str | None], at: datetime, anew: bool = False) -> None:
    """Write one item. *anew*: its text is another one, so its age and its review begin now."""
    from deerflow.agents.memory.backends.deermem.deermem.core.storage import _normalize_fact

    existing = None if row is None else _item(row, row.data)
    item = _normalize_fact(item, scope=scope, existing=existing)
    if anew:
        item["createdAt"] = item["updatedAt"]
    columns = _columns(item, at, host)
    changed_text = row is not None and row.text != columns["text"]
    if row is None or changed_text:
        _with_words([columns], held)
    if row is None:
        session.add(MemoryItemRow(**held.memory._asdict(), **columns))
    else:
        for name, value in columns.items():
            setattr(row, name, value)
        for name in ("words", "cutter") if "words" in columns else ():
            # Also when they are what this session read: ``store_words`` may have stored those of the old text since.
            flag_modified(row, name)
        if anew:
            row.review_at = None
    session.flush()
    if changed_text:
        session.execute(delete(MemoryItemVectorRow).where(MemoryItemVectorRow.n == row.n))


def _take_origin(whole: Mapping[str, Any], origin: Origin, held: Held, *, learned: bool) -> dict[str, Any]:
    """The item now comes from there, with the same text."""
    taken = {**whole, "origin": _told(origin, held), "source": _source_of(origin, learned)}
    if _holds(origin, learned):
        since = _held_from(origin)
        taken["heldSince"] = max(since, whole.get("heldSince") or since, key=_when)
    if origin.kind == HAND:
        taken[BY_HAND] = True
    return taken


def add_item(
    session: Session,
    held: Held,
    content: str,
    *,
    category: str,
    confidence: float,
    origin: Origin,
    scope: dict[str, str | None],
    more: Mapping[str, Any] | None = None,
    learned: bool = False,
    covered: bool = False,
    fresh: bool = False,
    limit: int | None = None,
    notes: int | None = None,
) -> Done:
    """Add an item, unless its text is there.

    Then a page's act and a person's newer message still make it theirs; anybody else
    changes nothing, but what a person has said at any time is held. *learned* is for the step that learns from a conversation: an old text
    of an item is not a new item to it, but either *covered* by what the item says now or
    the item said again. *fresh*: the caller has looked, and no item says or said this.
    *more*: further fields of the contract. With *limit* the longest
    unused lasting items make room, never one typed by hand; ``FULL`` if none may go.
    *notes* as in ``note_dropped``.
    """
    content, at = _clean(content), _now()
    key = same_text(content)
    row = None if fresh else _saying(session, held, key)
    if row is not None:
        if limit is not None and row.expires_at is not None:
            again = partial(add_item, session, held, content, category=category, confidence=confidence, origin=origin, scope=scope, more=more, learned=learned, covered=covered)
            return _if_there_is_room(session, _where_it_is(session, held, row, scope)[0], again, limit, notes)
        whole = _whole(row, row.data, row.earlier)
        if origin.kind == HAND or (learned and origin.kind == PERSON and _newer(origin, whole["origin"])):
            there, scope = _where_it_is(session, held, row, scope)
            item, host = _split(_take_origin(whole, origin, held, learned=learned))
            # Typed, or said as lasting, it is lasting. Said again for a time, it lasts to the later end.
            ends = (more or {}).get(EXPIRES_AT)
            if origin.kind == HAND or ends is None:
                item.pop(EXPIRES_AT, None)
            elif EXPIRES_AT in item:
                item[EXPIRES_AT] = max(item[EXPIRES_AT], ends, key=_when)
            _store_one(session, there, row, item, host, scope=scope, at=at)
            _changed(session, there.row, at)
        elif EXPIRES_AT in whole and not learned:
            # A tool was asked to remember it, so it stays.
            there, scope = _where_it_is(session, held, row, scope)
            item, host = _split(whole)
            item.pop(EXPIRES_AT)
            _store_one(session, there, row, item, host, scope=scope, at=at)
            _changed(session, there.row, at)
            return DoneElsewhere.of(held, STORED, row)
        else:
            # Whoever wanted to add it has use for it.
            row.used_at = at
            if origin.kind == PERSON and "heldSince" not in whole:
                # Somebody has said it all the same, so another reply does not change it.
                row.held_since = _when(_held_from(origin))
            session.flush()
        return DoneElsewhere.of(held, THERE, row)
    if learned and not fresh and (row := once_said(session, held, key)) is not None:
        if covered:
            return DoneElsewhere.of(held, THERE, row)
        there, scope = _where_it_is(session, held, row, scope)
        return change_item(session, there, row.id, origin=origin, scope=scope, content=content, learned=True, restates=True)
    item_id = f"fact_{uuid.uuid4().hex}"
    item = {
        **{name: value for name, value in (more or {}).items() if name not in HOST_FIELDS and name != BY_HAND},
        "id": item_id,
        "content": content,
        "category": without_nul(category).strip() or "context",
        "confidence": confidence,
        "revision": 1,
        "source": _source_of(origin, learned),
        **({BY_HAND: True} if origin.kind == HAND else {}),
    }
    host = _from_there(origin, held, learned=learned)
    _store_one(session, held, None, item, host, scope=scope, at=at)
    room = make_room(session, held, limit, new=[item_id], notes=notes) if limit is not None else Room((), 0)
    if room.without:
        # Nothing may go for it, so nothing did.
        session.execute(delete(MemoryItemRow).where(where(held.memory), MemoryItemRow.id == item_id))
        return Done(FULL, None)
    _changed(session, held.row, at)
    return Done(STORED, item_id, room.dropped)


def _if_there_is_room(session: Session, held: Held, change: Callable[[], Done], limit: int, notes: int | None) -> Done:
    """Change an item that has an end. If that makes it lasting, it needs room as a new one does; without any nothing changes, and it is ``FULL``."""
    with session.begin_nested() as kept:
        done = change()
        if session.scalar(select(MemoryItemRow.expires_at).where(where(held.memory), MemoryItemRow.id == done.id)) is not None:
            return done
        room = make_room(session, held, limit, new=[done.id], notes=notes)
        if room.without:
            kept.rollback()
            return Done(FULL, None)
    result = done._replace(dropped=room.dropped)
    if isinstance(done, DoneElsewhere):
        result.memory = done.memory
    return result


def change_item(
    session: Session,
    held: Held,
    item_id: str,
    *,
    origin: Origin,
    scope: dict[str, str | None],
    content: str | None = None,
    category: str | None = None,
    confidence: float | None = None,
    revision: int | None = None,
    learned: bool = False,
    restates: bool = False,
    more: Mapping[str, Any] = MappingProxyType({}),
    lasting: bool = False,
    limit: int | None = None,
    notes: int | None = None,
) -> Done:
    """Change an item; its old text is kept with it. ``KeyError`` if there is none; a conflict if it has another *revision*.
    *more*: further fields of the contract, which belong to the new text. No ``sourceError``: a run
    is given it as what to avoid, and here it would tell of the old text.

    If another item has the new text already, this one goes into it. *learned*: a held item
    is changed only by what a person said after it was held; if the new text only
    *restates* what was said before, by nothing but a person. An item with an end loses
    it where the change was made by hand, or with *lasting*. *limit* and *notes* as in
    ``add_item``, for one that is lasting after this and was not.
    """
    row, at = _named_one(session, held.memory, item_id, revision), _now()
    whole = _whole(row, row.data, row.earlier)
    if learned and _held_against(whole, origin, restates=restates):
        return Done(REFUSED, item_id)
    before, after, anew = whole, dict(whole), False
    if category is not None:
        after["category"] = without_nul(category).strip() or "context"
    if confidence is not None:
        after["confidence"] = confidence
    if content is not None and (content := _clean(content)) != whole["content"]:
        key = same_text(content)
        anew = key != row.same
        twin = _saying(session, held, key, MemoryItemRow.n != row.n) if anew else None
        if twin is not None:
            merge = partial(_merge, session, held, row, twin, origin=origin, scope=scope, at=at, category=category, confidence=confidence, learned=learned)
            # A lasting source frees a place only in its own memory.
            if limit is not None and twin.expires_at is not None and (row.expires_at is not None or _of(twin) != held.memory):
                destination, _ = _where_it_is(session, held, twin, scope)
                return _if_there_is_room(session, destination, merge, limit, notes)
            return merge()
        after = _take_origin(after, origin, held, learned=learned)
        after["content"] = content
        after.pop("title", None)
        if anew:
            # What was known of the old text only.
            for name in ("sourceError", "origins", "expected_valid_days", "lastConfirmedAt", "confirmationCount"):
                after.pop(name, None)
            after.update({name: value for name, value in more.items() if name != "sourceError"})
            after["earlier"] = _old_texts(*whole.get("earlier", ()), _replaced(whole, _told(origin, held), free=not _holds(origin, learned)), without=key)
    if lasting or (origin.kind == HAND and after != before):
        after.pop(EXPIRES_AT, None)
    if after == before:
        return Done(THERE, item_id)

    def store() -> Done:
        _store_one(session, held, row, *_split(after), scope=scope, at=at, anew=anew)
        _changed(session, held.row, at)
        return Done(STORED, item_id)

    if limit is not None and row.expires_at is not None:
        return _if_there_is_room(session, held, store, limit, notes)
    return store()


def _merge(session, held, row, twin, *, origin, scope, at, category, confidence, learned) -> Done:
    """The text *row* was to have is *twin*'s, so what *row* said before and where that came from go there."""
    gone, whole = _whole(row, row.data, row.earlier), _whole(twin, twin.data, twin.earlier)
    after = dict(whole)
    if origin.kind == HAND or (origin.kind == PERSON and _newer(origin, whole["origin"])):
        after = _take_origin(after, origin, held, learned=learned)
        after["origins"] = [*whole.get("origins", ()), whole["origin"]][-OTHER_ORIGINS:]
    held_since = [moment for moment in (after.get("heldSince"), gone.get("heldSince"), _held_from(origin) if _holds(origin, learned) else None) if moment]
    if held_since:
        after["heldSince"] = max(held_since, key=_when)
    if BY_HAND in gone:
        after[BY_HAND] = True
    # One that lasts is not lost in one that ends.
    if origin.kind == HAND or EXPIRES_AT not in gone:
        after.pop(EXPIRES_AT, None)
    elif EXPIRES_AT in after:
        after[EXPIRES_AT] = max(after[EXPIRES_AT], gone[EXPIRES_AT], key=_when)
    if category is not None:
        after["category"] = without_nul(category).strip() or "context"
    if confidence is not None:
        after["confidence"] = confidence
    stay, free = whole.get("earlier", ()), not _holds(origin, learned)
    come = (*gone.get("earlier", ()), _replaced(gone, _told(origin, held), free=free))
    if free:
        # No old text makes room for these.
        come = [old for old in come if old["same"] not in {its["same"] for its in stay}][: OLD_TEXTS - len(stay)]
    after["earlier"] = _old_texts(*sorted((*stay, *come), key=lambda old: _when(old["changed"]["at"])), without=twin.same)
    there, scope = _where_it_is(session, held, twin, scope)
    session.delete(row)
    session.flush()
    _store_one(session, there, twin, *_split(after), scope=scope, at=at)
    _changed(session, held.row, at)
    if there.row is not held.row:
        _changed(session, there.row, at)
    return DoneElsewhere.of(held, MERGED, twin)


def remove_item(session: Session, held: Held, item_id: str, *, origin: Origin, revision: int | None = None, learned: bool = False, over: bool = False, judged: bool = False) -> Done:
    """Delete an item with its old texts and origins. The memory keeps when, and when it was asked for, so that nobody learns it again from earlier talk.

    *over*: it isn't true any longer, and nobody asked to forget it; then no time is kept. Errors and *learned* as in ``change_item``.
    *judged*: the caller has asked already whether it is held against *origin*.
    """
    row, at = _named_one(session, held.memory, item_id, revision), _now()
    if learned and not judged and _held_against(_whole(row, row.data, row.earlier), origin):
        return Done(REFUSED, item_id)
    session.delete(row)
    if not over and (not learned or origin.kind == PERSON):
        note_deletion(session, held, at=at, said=at if not learned else _moment(origin.at, at))
    _changed(session, held.row, at)
    return Done(REMOVED, item_id)


def note_deletion(session: Session, held: Held, *, at: datetime, said: datetime) -> None:
    """When something was deleted, and when somebody asked for that. Neither goes back, whatever a clock says."""
    kept = deletions_of(session, held)
    kept.deleted_at, kept.deleted_said_at = max(at, kept.deleted_at or at), max(said, kept.deleted_said_at or said)


# --- a deleted account in the items of synths --------------------------------------------------


def _naming(person_id: str) -> ColumnElement[bool]:
    """The stored JSON of an item has this id as a value. ``without_person`` decides whether an origin names it."""
    quoted = json.dumps(person_id)
    return or_(cast(MemoryItemRow.data, Text).contains(quoted, autoescape=True), cast(MemoryItemRow.earlier, Text).contains(quoted, autoescape=True))


def synths_naming(session: Session, person_id: str) -> list[str]:
    """The synths whose memory may name this person as one it has something from. It reads all items of synths."""
    row = MemoryItemRow
    return list(session.scalars(select(row.instance_id).where(row.user_id == "", _naming(person_id)).distinct().order_by(row.instance_id)))


def take_out_person(session: Session, held: Held, person_id: str, *, after: int = 0) -> tuple[int | None, int]:
    """Take the person's id and name out of where the items of this memory come from; the texts stay.

    Some items at a time, beginning behind *after*: where the next call begins, ``None``
    at the end, and how many items it changed. No revision changes, since nothing did
    that whoever reads a memory is shown.
    """
    row = MemoryItemRow
    found = session.execute(select(row.n, row.data, row.earlier).where(where(held.memory), row.n > after, _naming(person_id)).order_by(row.n).limit(_NAMING_AT_ONCE)).all()
    changed = []
    for n, data, earlier in found:
        clean = {"data": without_person(data, person_id), "earlier": without_person(earlier, person_id)}
        if clean["data"] is not data or clean["earlier"] is not earlier:
            changed.append({"n": n, **clean})
    if changed:
        session.execute(update(row), changed)
    return (found[-1].n if len(found) == _NAMING_AT_ONCE else None), len(changed)


# --- several items ---------------------------------------------------------------------------


def in_order(only: ColumnElement[bool]) -> Select:
    """Take these items by ``n``; a delete alone takes them as they happen to be stored, and two could wait for each other."""
    return select(func.count()).select_from(select(MemoryItemRow.n).where(only).order_by(MemoryItemRow.n).with_for_update().subquery())


def _delete_all(session: Session, only: ColumnElement[bool]) -> None:
    if session.get_bind().dialect.name == "postgresql":
        session.execute(in_order(only))
    session.execute(delete(MemoryItemRow).where(only).execution_options(synchronize_session=False))


def forget_synths(session: Session, instance_ids: Collection[str]) -> None:
    """Delete the memories of these synths and the items of what people had with them; those people's rows stay."""
    if session.get_bind().dialect.name == "postgresql":
        row = MemoryClearingRow
        session.execute(select(row.user_id).where(row.agent_name.in_([WITH_SYNTH + instance_id for instance_id in instance_ids])).order_by(row.user_id, row.agent_name).with_for_update())
    session.execute(delete(AgentMemoryRow).where(AgentMemoryRow.instance_id.in_(instance_ids)))
    _delete_all(session, MemoryItemRow.instance_id.in_(instance_ids))


def _reset_vectors(row: MemoryClearingRow | AgentMemoryRow) -> None:
    """Require a full pass after a clear or replacement, even for the same model."""
    row.vectors_of, row.vectors_at = "", 0


def clear(session: Session, held: Held) -> int:
    """Delete the items of this memory, and the notes of what was dropped. When it was cleared, its number or epoch is for the caller to set."""
    gone = session.execute(delete(MemoryItemRow).where(_rows_in(held.memory)).execution_options(synchronize_session=False)).rowcount
    _reset_vectors(held.row)
    held.row.dropped = None
    _changed(session, held.row, _now())
    return gone


def hold_synth(session: Session, instance_id: str) -> bool:
    """After the account, hold the synth until its memory with this person has changed."""
    status = session.scalar(select(AgentInstanceRow.status).where(AgentInstanceRow.id == instance_id).with_for_update(read=True))
    return status not in (None, "deleted")


def clear_with_synth(session: Session, user_id: str, instance_id: str) -> Held:
    """Empty what this person has with this synth, and no other memory: a new number, and what was said up to now is forgotten.

    One step, whoever keeps the items. For the person alone, also when they have lost access.
    """
    held, now = lock(session, of_person_with(user_id, instance_id)), _now()
    held.row.number += 1
    held.row.cleared_at = max(held.row.cleared_at or now, now)
    clear(session, held)
    return held


def clear_person(session: Session, user_id: str) -> list[MemoryClearingRow]:
    """``clear`` for everything of a person's, also what they have with a synth. Their rows, the main chat's first."""
    user_id = make_safe_user_id(user_id)
    main = lock(session, of_person(user_id)).row
    # Nobody adds a row while the main chat's is held.
    rows = [main, *_rows_of(session, user_id, MemoryClearingRow.agent_name != WHOLE)]
    _delete_all(session, MemoryItemRow.user_id == user_id)
    at = _now()
    for row in rows:
        _reset_vectors(row)
        row.dropped = None
        _changed(session, row, at)
    return rows


def agents_with_items(session: Session, user_id: str, agent_names: Collection[str]) -> list[str]:
    row, clearing, user = MemoryItemRow, MemoryClearingRow, make_safe_user_id(user_id)
    items = select(row.agent_name).where(row.user_id == user, row.instance_id == "", row.agent_name.in_(agent_names))
    kept = select(clearing.agent_name).where(clearing.user_id == user, clearing.agent_name.in_(agent_names), clearing.files == "kept")
    return list(session.scalars(items.union(kept).order_by("agent_name")))


# How many of a person's runs a deletion looks at.
_LAST_RUNS = 100


def forget_agent(session: Session, user_id: str, agent_name: str, deleted_at: datetime | None = None, *, discard_files: bool = False) -> None:
    """A custom agent was deleted, now or at *deleted_at*: its items go. What was said before may not bring them back into another memory of the person's.

    For ``memory_clearings``, which holds the main chat's row and has set the time and the number of this one.
    """
    memory, row, at = of_person(user_id, agent_name), MemoryClearingRow, deleted_at or _now()
    if deleted_at is None:
        # What it still has running or waiting writes nothing more from here on. Each of these runs has
        # a record already, whose time counts too: another Gateway's clock may be ahead of this one's.
        # Such a run is new, so it is among the last that changed.
        run = RunRow
        last = select(run.created_at).where(run.user_id == user_id).order_by(run.change_seq.desc()).limit(_LAST_RUNS).subquery()
        latest = session.scalar(select(type_coerce(func.max(last.c.created_at), UtcDateTime)))
        at = max(at, latest or at)
    later = or_(row.one_cleared_at.is_(None), row.one_cleared_at < at)
    change = update(row).where(row.user_id == memory.user_id, row.agent_name == memory.agent_name)
    if discard_files:
        change = change.values(files="moved")
    session.execute(change.values(one_cleared_at=case((later, at), else_=row.one_cleared_at)))
    if forget_before(session, user_id, agent_name, deleted_at):
        main = session.get_one(row, (memory.user_id, WHOLE))
        main.one_cleared_at = max(main.one_cleared_at or at, at)
        session.flush()


def forget_before(session: Session, user_id: str, agent_name: str, at: datetime | None) -> bool:
    """Delete what this custom agent remembered before *at*, or all of it, and say whether there was anything."""
    memory = of_person(user_id, agent_name)
    before = [] if at is None else [MemoryItemRow.made_at < at]
    if session.scalar(select(MemoryItemRow.n).where(where(memory), *before).limit(1)) is None:
        return False
    held = lock(session, memory)
    session.execute(delete(MemoryItemRow).where(where(memory), *before).execution_options(synchronize_session=False))
    _reset_vectors(held.row)
    held.row.dropped = None
    _changed(session, held.row, _now())
    return True


def forget_person(session: Session, user_id: str, *, agent_name: str | None = None) -> None:
    """Delete the items of a person whose account is gone, with *agent_name* those of one memory. No row is made that would stay."""
    theirs = MemoryItemRow.user_id == make_safe_user_id(user_id) if agent_name is None else where(of_person(user_id, agent_name))
    _delete_all(session, theirs)


def drop_run_out(session: Session, held: Held) -> None:
    """Delete what has run out in this person's memories; the main chat's row is held with any of them.

    No revision changes: no reader was shown these any more. A synth's memory has none.
    """
    if takes_short_lived(held.memory):
        row = MemoryItemRow
        session.execute(delete(row).where(row.user_id == held.memory.user_id, row.instance_id == "", row.expires_at <= _run_out_by()).execution_options(synchronize_session=False))


def keep_short(session: Session, held: Held) -> Sequence[str]:
    """Hold the limit of short-lived items: the oldest go. That is no deletion somebody asked for, so no time is kept."""
    row = MemoryItemRow
    # One that ran out during a learning round is still there, but it takes no place from a live one.
    beyond = select(row.id).where(where(held.memory), row.expires_at > _now()).order_by(row.made_at.desc(), row.n.desc()).offset(SHORT_LIVED_AT_MOST)
    if going := session.scalars(beyond).all():
        session.execute(delete(row).where(_rows_in(held.memory), row.id.in_(going)).execution_options(synchronize_session=False))
        _changed(session, held.row, _now())
    return going


def note_dropped(held: Held, ids: Sequence[str], limit: int, *, most: int | None = None) -> None:
    """Keep the ids of what was dropped to hold *limit*. The latest ``NOTES_OF_DROPPED`` notes stay, or fewer if the caller wants no more than *most*."""
    most = NOTES_OF_DROPPED if most is None else min(most, NOTES_OF_DROPPED)
    if ids and most > 0:
        held.row.dropped = [*(held.row.dropped or []), {"at": _now().isoformat(), "limit": limit, "ids": list(ids)}][-most:]


def make_room(session: Session, held: Held, limit: int, *, new: Sequence[str] = (), notes: int | None = None) -> Room:
    """Drop the lasting items whose last use is oldest, until *limit* holds.

    Called after the change, in its transaction, with the ids of the lasting items
    it added. Drops at most ``DROPPED_BEYOND_ADDED`` more than those, so a lowered
    limit is reached over several saves. Never drops what a person typed by hand,
    nor the *new* ones: those without room are for the caller to take back or refuse.
    Items with an end take no part.
    """
    row = MemoryItemRow
    lasting = (where(held.memory), row.expires_at.is_(None))
    over = session.scalar(select(func.count()).select_from(row).where(*lasting)) - limit
    if over <= 0:
        return Room((), 0)
    free = select(row.n, row.id).where(*lasting, row.by_hand.is_(False), row.id.not_in(new)).order_by(row.used_at, row.n).limit(min(over, len(new) + DROPPED_BEYOND_ADDED))
    going = session.execute(free).all()
    if going:
        session.execute(delete(row).where(row.n.in_([n for n, _id in going])).execution_options(synchronize_session=False))
        note_dropped(held, [id_ for _n, id_ in going], limit, most=notes)
        session.flush()
    return Room(tuple(id_ for _n, id_ in going), max(0, min(over, len(new)) - len(going)))


def count_use(session: Session, memory: Memory, ids: Collection[str], *, at: datetime, always: bool = False) -> int:
    """Note that these items were used, in a transaction of its own; how many it noted.

    Within a day it is noted once, unless *always*. No revision changes. A row that
    somebody is writing is passed over, so this waits for nobody on PostgreSQL;
    SQLite has one writer, and there it waits as long as the connection allows.
    """
    if not ids:
        return 0
    row = MemoryItemRow
    before = at if always else at - USED_AGAIN_AFTER
    free = select(row.n).where(where(memory), row.id.in_(set(ids)), row.used_at < before).order_by(row.n).with_for_update(skip_locked=True)
    return session.execute(update(row).where(row.n.in_(free)).values(used_at=at).execution_options(synchronize_session=False)).rowcount


# --- a page --------------------------------------------------------------------------------

# Newest first; of two made at one time, the one added last.
_LISTED = (MemoryItemRow.made_at.desc(), MemoryItemRow.n.desc())
_AS_TEXT = (cast(MemoryItemRow.data, Text).label("data"), cast(MemoryItemRow.earlier, Text).label("earlier"))


def _listed_after(memory: Memory, at: datetime, n: Any) -> ColumnElement[bool]:
    return or_(MemoryItemRow.made_at < at, and_(MemoryItemRow.made_at == at, MemoryItemRow.n < n))


def person_page_rows(session: Session, memory: Memory, *, before: tuple[datetime, str] | None, limit: int, numbers: Collection[int] | None = None) -> Sequence[Any]:
    """A page over the main chat and custom agents. An id is unique only within its agent."""
    row = MemoryItemRow
    asked = select(row.n, row.agent_name, row.made_at, *row_columns(whole=True))
    if numbers is not None:
        asked = asked.where(all_of(memory), row.n.in_(numbers))
    else:
        # Across several agents the index cannot answer in order. Sort just the keys, then fetch the page's texts.
        keys = select(row.n).where(all_of(memory))
        if before is not None:
            at, address = before
            item_id, _, agent = address.partition("@")
            last = select(row.n).where(all_of(memory), row.agent_name == agent, row.id == item_id).correlate(None).scalar_subquery()
            keys = keys.where(_listed_after(memory, at, func.coalesce(last, 2**63 - 1)))
        asked = asked.where(row.n.in_(keys.order_by(*_LISTED).limit(limit)))
    return session.execute(asked.order_by(*_LISTED).limit(limit)).all()


def person_page_counts(session: Session, memory: Memory) -> Sequence[Any]:
    """One count for each of this person's memories with items on the page."""
    row = MemoryItemRow
    lasting = row.expires_at.is_(None)
    return session.execute(select(row.agent_name, func.count(), func.count().filter(lasting), func.count().filter(lasting, row.by_hand)).where(all_of(memory)).group_by(row.agent_name).order_by(row.agent_name)).all()


def page_rows(session: Session, memory: Memory, *, before: tuple[datetime, str] | None = None, limit: int) -> Sequence[Any]:
    """The next *limit* items after *before* (when the last one was made, and its id), whole, as ``items_of(whole=True)`` takes them.

    If the item of *before* is gone, those made at the same time are listed again; none is passed over.
    """
    conditions = [where(memory)]
    if before is not None:
        at, item_id = before
        last = select(MemoryItemRow.n).where(where(memory), MemoryItemRow.id == item_id).correlate(None).scalar_subquery()
        conditions.append(_listed_after(memory, at, func.coalesce(last, 2**63 - 1)))
    columns = [column for column in _WHOLE if column not in (MemoryItemRow.data, MemoryItemRow.earlier)]
    return session.execute(select(MemoryItemRow.n, MemoryItemRow.made_at, *columns, *_AS_TEXT).where(*conditions).order_by(*_LISTED).limit(limit)).all()


def text_rows(session: Session, memory: Memory, *, after: Any = None, limit: int | None = None) -> Sequence[Any]:
    """What a search looks through, all or *limit* items at a time: hand the last row of one call to the next as *after*."""
    conditions = [where(memory)]
    if after is not None:
        conditions.append(_listed_after(memory, after.made_at, after.n))
    row = MemoryItemRow
    return session.execute(select(row.n, row.made_at, row.id, row.text, row.by_hand, row.expires_at).where(*conditions).order_by(*_LISTED).limit(limit)).all()


def rows_numbered(session: Session, memory: Memory, numbers: Collection[int]) -> Sequence[Any]:
    """The items with these ``n``, whole, in the order they are listed; one that is gone is left out."""
    columns = [column for column in _WHOLE if column not in (MemoryItemRow.data, MemoryItemRow.earlier)]
    return session.execute(select(MemoryItemRow.n, MemoryItemRow.made_at, *columns, *_AS_TEXT).where(where(memory), MemoryItemRow.n.in_(numbers)).order_by(*_LISTED)).all()


def page_counts(session: Session, memory: Memory) -> tuple[int, int, int]:
    """How many items there are, how many of them are lasting, and how many of those a person typed."""
    lasting = MemoryItemRow.expires_at.is_(None)
    found = session.execute(select(func.count(), func.count().filter(lasting), func.count().filter(lasting, MemoryItemRow.by_hand)).select_from(MemoryItemRow).where(where(memory))).one()
    return tuple(found)
