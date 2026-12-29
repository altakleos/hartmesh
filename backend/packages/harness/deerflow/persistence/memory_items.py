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
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Collection, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

from sqlalchemy import JSON, BigInteger, Boolean, ColumnElement, Double, Index, Integer, PrimaryKeyConstraint, Select, String, Text, and_, cast, delete, false, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from deerflow.config.paths import make_safe_user_id
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.base import Base
from deerflow.persistence.clock import UtcDateTime
from deerflow.persistence.memory_clearings import WHOLE, WITH_SYNTH, MemoryClearingRow, memory_name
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
# The field that says so in an item as the contract gives it; absent when nobody typed the item.
BY_HAND = "byHand"
# Names kept for what the host itself will say of where an item came from. No file and no client brings them.
HOST_FIELDS = ("origin", "origins", "earlier", "heldSince")
# More ids than this are looked for by reading the whole memory.
_BY_ID = 500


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
    # The different words of the text, and what cut them; '' as long as nothing has.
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


def where(memory: Memory) -> ColumnElement[bool]:
    """The items of this memory and of no other."""
    row = MemoryItemRow
    return and_(row.instance_id == memory.instance_id, row.user_id == memory.user_id, row.agent_name == memory.agent_name)


def same_text(content: str) -> str:
    """Equal for two texts that the default backend takes for the same (``_manual_fact_content_key``)."""
    return hashlib.sha256("\n".join(content.strip().casefold().splitlines()).encode("utf-8")).hexdigest()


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


def _add_row(session: Session, user_id: str, agent_name: str) -> None:
    insert_new = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    session.execute(insert_new(MemoryClearingRow).values(user_id=user_id, agent_name=agent_name).on_conflict_do_nothing(index_elements=["user_id", "agent_name"]))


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
        _rows_of(session, memory.user_id, MemoryClearingRow.agent_name == WHOLE)
        if name != WHOLE:
            _add_row(session, memory.user_id, name)
        found = _rows_of(session, memory.user_id, MemoryClearingRow.agent_name.in_(wanted))
    return Held(memory, next(row for row in found if row.agent_name == name))


def _changed(session: Session, row: MemoryClearingRow | AgentMemoryRow, at: datetime) -> None:
    row.revision += 1
    row.changed_at = at
    session.flush()


# --- reading -------------------------------------------------------------------------------

_KEPT = (MemoryItemRow.id, MemoryItemRow.text, MemoryItemRow.category, MemoryItemRow.confidence, MemoryItemRow.revision, MemoryItemRow.by_hand, MemoryItemRow.data)


def _item(row: Any, data: dict[str, Any]) -> dict[str, Any]:
    item = {**data, "id": row.id, "content": row.text, "category": row.category, "confidence": row.confidence, "revision": row.revision}
    return {**item, BY_HAND: True} if row.by_hand else item


def _found(session: Session, memory: Memory, ids: Collection[str] | None) -> list[tuple[int, dict[str, Any]]]:
    if ids is not None and not ids:
        return []
    some = [MemoryItemRow.id.in_(ids)] if ids is not None and len(ids) <= _BY_ID else []
    rows = session.execute(select(MemoryItemRow.n, *_KEPT).where(where(memory), *some).order_by(MemoryItemRow.n))
    return [(row.n, _item(row, row.data)) for row in rows if ids is None or row.id in ids]


def read_items(session: Session, memory: Memory, ids: Collection[str] | None = None) -> list[dict[str, Any]]:
    """The items as the memory contract gives them, in the order they were added; with *ids*, those of them."""
    return [item for _n, item in _found(session, memory, None if ids is None else set(ids))]


def read_rows(session: Session, memory: Memory) -> Sequence[Any]:
    """The first half of ``read_items``, for a caller whose session is on an event loop. ``items_of`` is the slow half, for a thread."""
    kept = (cast(column, Text).label("data") if column is MemoryItemRow.data else column for column in _KEPT)
    return session.execute(select(*kept).where(where(memory)).order_by(MemoryItemRow.n)).all()


def items_of(rows: Sequence[Any]) -> list[dict[str, Any]]:
    """The items in what ``read_rows`` gave. It needs no session."""
    return [_item(row, json.loads(row.data)) for row in rows]


def document_without_items(state: Any) -> dict[str, Any]:
    """What a memory's own row says, as the contract gives it: no item and no summary. *state* is the row, its two columns or ``None``."""
    from deerflow.agents.memory.backends.deermem.deermem.core.storage import create_empty_memory

    document = create_empty_memory()
    if state is not None:
        document["revision"] = state.revision
        if state.changed_at is not None:
            document["lastUpdated"] = state.changed_at.isoformat().removesuffix("+00:00") + "Z"
    return document


def read_document(session: Session, memory: Memory) -> dict[str, Any]:
    """The whole memory as the contract gives it, without a summary.

    The revision is read first: with a change in between, the items are newer than
    it says, and a save that rests on them is refused instead of undoing the change.
    """
    row = MemoryClearingRow if memory.user_id else AgentMemoryRow
    this = (row.user_id == memory.user_id, row.agent_name == _named(memory)) if memory.user_id else (row.instance_id == memory.instance_id,)
    state = session.execute(select(row.revision, row.changed_at).where(*this)).one_or_none()
    return {**document_without_items(state), "facts": read_items(session, memory)}


# --- writing -------------------------------------------------------------------------------


def _moment(value: Any, otherwise: datetime) -> datetime:
    try:
        moment = datetime.fromisoformat(value)
        return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        return otherwise


def _columns(item: dict[str, Any], at: datetime) -> dict[str, Any]:
    """An item as a row, apart from whose it is."""
    try:
        # As the document's check did: nothing that JSON or the database cannot hold.
        json.dumps(item, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError("A fact holds something that cannot be stored") from error
    if len(item["content"].encode("utf-8")) > MAX_TEXT_BYTES or len(item["id"]) > MAX_ID_CHARS:
        raise ValueError("A fact or its id is too long")
    if len(json.dumps({**item, "content": ""}, ensure_ascii=False).encode("utf-8")) > MAX_REST_BYTES:
        raise ValueError("A fact's details besides its text are too large (64 KiB at most)")
    return {
        "id": item["id"],
        "text": item["content"],
        "words": "",
        "cutter": "",
        "same": same_text(item["content"]),
        "category": item["category"],
        "confidence": item["confidence"],
        "revision": item["revision"],
        "made_at": _moment(item["createdAt"], at),
        "used_at": at,
        "by_hand": BY_HAND in item,
        "data": {key: value for key, value in item.items() if key not in ("id", "content", "category", "confidence", "revision", BY_HAND)},
    }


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


def apply_changes(session: Session, held: Held, changes: dict[str, Any], *, scope: dict[str, str | None], expected_revision: int, rebase: bool = False, take_by_hand: bool = False) -> list[dict[str, Any]]:
    """Store a change set of the memory contract: one item, or a whole changed memory.

    Only the rows that differ are written, and then the memory's revision; if none
    does, nothing is. Returns what was to be stored, as it is stored now. *rebase*
    allows that other items changed since *expected_revision*. Summaries are not
    stored; a change set with any rests on the whole memory and is not rebased.

    The mark for text typed by hand is taken from the items only with
    *take_by_hand*, which is for an import of a file and for a person's own page.
    Otherwise what an item says of it counts for nothing: a new one is not, and one
    that is there stays what it is, also with another text.
    """
    from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryFactRevisionConflict, MemoryManifestRevisionConflict, _normalize_fact

    upserts, deletes = changes.get("upserts") or [], changes.get("deletes") or []
    if type(expected_revision) is not int or not isinstance(upserts, list) or not isinstance(deletes, list) or not all(isinstance(item, dict) for item in upserts):
        raise ValueError("Invalid fact changes")
    if held.row.revision != expected_revision and not (rebase and changes.get("summaries") is None and (upserts or deletes)):
        raise MemoryManifestRevisionConflict("The memory has changed")

    incoming: dict[str, dict[str, Any]] = {}
    for given in upserts:
        item = {key: value for key, value in given.items() if key not in HOST_FIELDS}
        item["id"] = str(item.get("id") or f"fact_{uuid.uuid4().hex}")
        if "\0" in item["id"] or not item["id"].isascii():
            # ``_normalize_fact`` says the same, but PostgreSQL cannot even look for some of these.
            raise ValueError("fact.id may contain only letters, numbers, '_' and '-'")
        # PostgreSQL's text holds no NUL, which shows nowhere.
        item.update({key: without_nul(item[key]) for key in ("content", "category") if isinstance(item.get(key), str)})
        if item["id"] in incoming:
            raise ValueError("Two changes to one fact")
        incoming[item["id"]] = item
    going = {str(key) for key in deletes}
    if len(going) < len(deletes) or going & incoming.keys():
        raise ValueError("Two changes to one fact")

    there = {item["id"]: (n, item) for n, item in _found(session, held.memory, going | incoming.keys())}
    revisions = changes.get("deleteRevisions") or {}
    for key in going:
        if key not in there or revisions.get(key) != there[key][1]["revision"]:
            raise MemoryFactRevisionConflict("A fact to delete has changed")
    revisions, at = changes.get("upsertRevisions") or {}, _now()
    stored, new, other = [], [], []
    for key, item in incoming.items():
        n, existing = there.get(key, (None, None))
        expected = revisions.get(key)
        if expected != (existing and existing["revision"]):
            raise MemoryFactRevisionConflict("A fact to store has changed")
        said = item.pop(BY_HAND, None) is True
        if said if take_by_hand else existing is not None and BY_HAND in existing:
            item[BY_HAND] = True
        item["revision"] = expected or 1
        if existing is not None and _identical(item, existing) and _settled(existing, scope):
            stored.append(existing)
            continue
        item = _normalize_fact(item, scope=scope, existing=existing)
        stored.append(item)
        if existing is None:
            new.append({**held.memory._asdict(), **_columns(item, at)})
        elif item != existing:
            other.append({"n": n, **_columns(item, at)})

    if going:
        session.execute(delete(MemoryItemRow).where(MemoryItemRow.n.in_([there[key][0] for key in going])).execution_options(synchronize_session=False))
    if other:
        session.execute(update(MemoryItemRow), sorted(other, key=lambda row: row["n"]))
    if new:
        session.execute(insert(MemoryItemRow), new)
    if going or other or new:
        _changed(session, held.row, at)
    return stored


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


def clear(session: Session, held: Held) -> int:
    """Delete the items of this memory, and the notes of what was dropped. When it was cleared, its number or epoch is for the caller to set."""
    gone = session.execute(delete(MemoryItemRow).where(where(held.memory)).execution_options(synchronize_session=False)).rowcount
    held.row.dropped = None
    _changed(session, held.row, _now())
    return gone


def clear_person(session: Session, user_id: str) -> list[MemoryClearingRow]:
    """``clear`` for everything of a person's, also what they have with a synth. Their rows, the main chat's first."""
    user_id = make_safe_user_id(user_id)
    main = lock(session, of_person(user_id)).row
    # Nobody adds a row while the main chat's is held.
    rows = [main, *_rows_of(session, user_id, MemoryClearingRow.agent_name != WHOLE)]
    _delete_all(session, MemoryItemRow.user_id == user_id)
    at = _now()
    for row in rows:
        row.dropped = None
        _changed(session, row, at)
    return rows


def make_room(session: Session, held: Held, limit: int, *, new: Sequence[str] = ()) -> Room:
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
        note = {"at": _now().isoformat(), "limit": limit, "ids": [id_ for _n, id_ in going]}
        held.row.dropped = [*(held.row.dropped or []), note][-NOTES_OF_DROPPED:]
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
