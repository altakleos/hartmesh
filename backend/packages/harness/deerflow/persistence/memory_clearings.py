"""When a person's memory was last cleared, and what it is called since.

``agent_name`` ``""`` is the main chat, whose time counts for the whole memory,
the main chat and every custom agent; a custom agent's own row covers that agent
alone. A row without a time records no clearing. ``number`` is how often that
memory got a new name; all earlier names follow from it. A custom agent has a row
from before its first name is used. ``user_id`` is kept as the person's folder is named
(``make_safe_user_id``), whichever form a caller has. The time of a row never goes back. Every process reads
the rows; nobody caches them.

``record`` is for a memory that is cleared now, ``renew`` for one that also gets
a new name. ``begin``, then ``confirm`` or ``withdraw``, is for a change that may
clear it, where the change and its record must be one step for whoever saves
meanwhile; with ``renews`` it gets a new name too. ``read`` says what a memory may
still learn, ``read_in`` the same in a session the caller has open, ``names`` that
and what it is called, ``names_so_far`` what it was called before.
``instance_names_so_far`` is for an instance that is being deleted, ``keep_instance_names`` for
the private instances an account's deletion takes.

The ``_in`` forms take part in the caller's transaction. A transaction that adds
an agent's row or renews everything takes the main chat's row first, so none of
them misses the other's rows.

The rows go with their account (``app/gateway/account_data/register.py``). A
synth's clearing is a column of its memory row instead
(``agent_instance_memory.cleared_at``). What a person has with a synth has a row
here, named ``with.<synth>``: it is in ``names_so_far``, and never in ``names``.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, NamedTuple

from sqlalchemy import JSON, Boolean, ColumnElement, CompoundSelect, Index, Integer, PrimaryKeyConstraint, String, and_, case, delete, false, func, literal, or_, select, type_coerce, union_all, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, Session, mapped_column

from deerflow.config.paths import make_safe_user_id
from deerflow.persistence.agent_instances.model import AgentInstanceRow, AgentMemoryRow
from deerflow.persistence.base import Base
from deerflow.persistence.clock import UtcDateTime
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.user.model import UserRow

if TYPE_CHECKING:
    from deerflow.agents.memory.manager import InstanceMemoryName, MemoryName, PersonInstanceMemoryName, PersonMemoryName

WHOLE = ""
# How the row of a person's memory with a synth is named (``memory_items``); no agent's name has a dot.
WITH_SYNTH = "with."
# DeerMem's name for the memory of the main chat, which a caller may give instead of none.
_MAIN_CHAT = "__default__"
# A provisional row older than this is left by a process that died; it counts.
UNDER_WAY_FOR = timedelta(minutes=10)


class MemoryClearingRow(Base):
    __tablename__ = "memory_clearings"
    __table_args__ = (PrimaryKeyConstraint("user_id", "agent_name", name="pk_memory_clearings"),)

    user_id: Mapped[str] = mapped_column(String(255))
    agent_name: Mapped[str] = mapped_column(String(255))
    cleared_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    number: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # The rest is the state of the items in the database (``memory_items``).
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    vectors_of: Mapped[str] = mapped_column(String(255), default="", server_default="")
    vectors_at: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    changed_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    # The last deletion, and when the message was sent that asked for it.
    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    deleted_said_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    # Notes of the items dropped to make room: ids, never a text.
    dropped: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # In the main chat's row: the last clearing of one memory alone, whichever, and of the main chat's alone.
    # In a custom agent's, ``one_cleared_at`` is when the last agent of that name was deleted.
    one_cleared_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    main_cleared_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    # What became of this memory's files: '', 'moved', 'kept', or 'cleared_all' on the main row for every memory.
    files: Mapped[str] = mapped_column(String(16), default="", server_default="")


class MemoryClearingPendingRow(Base):
    """One import or deletion of an agent that is under way."""

    __tablename__ = "memory_clearings_pending"
    __table_args__ = (Index("ix_memory_clearings_pending_user", "user_id", "agent_name"),)

    token: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(255))
    agent_name: Mapped[str] = mapped_column(String(255))
    started_at: Mapped[datetime] = mapped_column(UtcDateTime)
    # Whether the memory gets a new name when this is confirmed.
    renews: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class InstanceMemoryNameLeftRow(Base):
    """The memory of a private instance that was deleted with its account, until it is removed."""

    __tablename__ = "instance_memory_names_left"
    __table_args__ = (Index("ix_instance_memory_names_left_account", "account_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid.uuid4().hex)
    account_id: Mapped[str] = mapped_column(String(255))
    instance_id: Mapped[str] = mapped_column(String(32))
    epoch: Mapped[int] = mapped_column(Integer)


class Clearing(NamedTuple):
    """*cleared_at*: what was said up to then is forgotten; None: never cleared.

    *under_way*: a change is being made and it is not known yet what counts.
    """

    cleared_at: datetime | None
    under_way: bool


class SynthClearing(NamedTuple):
    """``Clearing`` for a synth's memory and a person's in the database, which learn nothing from a stranger either, nor what a branch took over.

    *branched_at*: when the conversation was made as a branch. What was said before then is learned where it was said.
    """

    cleared_at: datetime | None
    under_way: bool
    branched_at: datetime | None


class MemoryState(NamedTuple):
    """``Clearing`` and, from the same read, the memory's names.

    *write*: the name to hand over to. *read*: the names to read; for the main
    chat that is *write* and then each custom agent's.
    """

    cleared_at: datetime | None
    under_way: bool
    write: PersonMemoryName
    read: tuple[PersonMemoryName, ...]


def memory_name(agent_name: str | None) -> str:
    """The one spelling of a memory in these tables, whatever a request's spelling."""
    name = (agent_name or WHOLE).lower()
    return WHOLE if name == _MAIN_CHAT else name


def _now() -> datetime:
    return datetime.now(UTC)


def _insert(session: AsyncSession):
    return pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert


async def _keep_latest(session: AsyncSession, user_id: str, agent_name: str, not_before: datetime | None = None, *, renew: bool = False, at: datetime | None = None) -> None:
    row = MemoryClearingRow
    at = at or (max(_now(), not_before) if not_before else _now())
    statement = _insert(session)(row).values(user_id=user_id, agent_name=agent_name, cleared_at=at, number=1 if renew else 0)
    time = statement.excluded.cleared_at
    later = or_(row.cleared_at.is_(None), row.cleared_at < time)
    # A new name is given also when the time on record is the later one.
    values = {"cleared_at": case((later, time), else_=row.cleared_at), "number": row.number + 1} if renew else {"cleared_at": time}
    await session.execute(statement.on_conflict_do_update(index_elements=["user_id", "agent_name"], set_=values, where=None if renew else later))


async def _hold_main_chat(session: AsyncSession, user_id: str) -> None:
    """Make the main chat's row if need be and keep it locked until the transaction ends."""
    statement = _insert(session)(MemoryClearingRow).values(user_id=user_id, agent_name=WHOLE)
    await session.execute(statement.on_conflict_do_update(index_elements=["user_id", "agent_name"], set_={"number": MemoryClearingRow.number}))


async def _is_gone(session: AsyncSession, account: ColumnElement[bool]) -> bool:
    """Whether this account was deleted, held so that it is not until this transaction ends."""
    row = UserRow
    if session.get_bind().dialect.name == "sqlite":
        # It holds no row for a reader. This write changes nothing, and until it ends nobody else writes.
        held = update(row).where(account).values(released_at=row.released_at).returning(row.released_at).execution_options(synchronize_session=False)
    else:
        held = select(row.released_at).where(account).with_for_update(read=True)
    return await session.scalar(held) is not None


async def _account_gone(session: AsyncSession, user_id: str) -> bool:
    """``_is_gone`` for whoever is about to write: the rows of a deleted account are gone or go, and no new one is made."""
    return await _is_gone(session, UserRow.id == user_id)


async def record_in(session: AsyncSession, user_id: str, agent_name: str | None = None, *, not_before: datetime | None = None) -> None:
    """The memory is cleared now; without *agent_name*, the whole of it."""
    if not await _account_gone(session, user_id):
        await _record(session, user_id, agent_name, not_before=not_before)


async def _record(session: AsyncSession, user_id: str, agent_name: str | None, *, not_before: datetime | None = None) -> None:
    """``record_in`` for an account that is held already."""
    user_id, name = make_safe_user_id(user_id), memory_name(agent_name)
    if name:
        await _hold_main_chat(session, user_id)
    await _keep_latest(session, user_id, name, not_before)


async def renew_in(session: AsyncSession, user_id: str, agent_name: str | None = None, *, not_before: datetime | None = None, at: datetime | None = None) -> None:
    """``record_in``, or with *at* as if it had been then, and the memory gets a new name; of the whole memory, each of its names."""
    if not await _account_gone(session, user_id):
        await _renew(session, user_id, agent_name, not_before=not_before, at=at)


async def _renew(session: AsyncSession, user_id: str, agent_name: str | None, *, not_before: datetime | None = None, at: datetime | None = None) -> None:
    """``renew_in`` for an account that is held already."""
    row = MemoryClearingRow
    user_id, name = make_safe_user_id(user_id), memory_name(agent_name)
    if name:
        await _hold_main_chat(session, user_id)
    await _keep_latest(session, user_id, name, not_before, renew=True, at=at)
    if not name:
        await session.execute(update(row).where(row.user_id == user_id, row.agent_name != WHOLE).values(number=row.number + 1))


async def begin_in(session: AsyncSession, user_id: str, agent_name: str | None = None, *, renews: bool = False) -> str:
    """A change starts that may clear the memory; the token answers for it."""
    token = uuid.uuid4().hex
    if await _account_gone(session, user_id):
        return token
    session.add(MemoryClearingPendingRow(token=token, user_id=make_safe_user_id(user_id), agent_name=memory_name(agent_name), started_at=_now(), renews=renews))
    await session.flush()
    return token


async def confirm_in(session: AsyncSession, token: str) -> bool:
    """The change was made: the memory counts as cleared now, and never from before it began. A token answered before changes nothing, and ``False`` says so.

    With ``renews`` a custom agent was deleted, whose items in the database go with it.
    """
    pending = MemoryClearingPendingRow
    # The account is held before the row, as whoever deletes the account does.
    gone = await _is_gone(session, UserRow.id.in_(select(pending.user_id).where(pending.token == token)))
    found = (await session.execute(delete(pending).where(pending.token == token).returning(pending.user_id, pending.agent_name, pending.started_at, pending.renews))).one_or_none()
    if found is not None and not gone:
        await (_renew if found.renews else _record)(session, found.user_id, found.agent_name, not_before=found.started_at)
        if found.renews:
            await _forget_items(session, found.user_id, found.agent_name)
    return found is not None


async def _forget_items(session: AsyncSession, user_id: str, agent_name: str, deleted_at: datetime | None = None) -> None:
    from deerflow.agents.memory.database_storage import people_in_database
    from deerflow.persistence.memory_items import forget_agent

    await session.run_sync(forget_agent, user_id, agent_name, deleted_at, discard_files=await asyncio.to_thread(people_in_database))


async def _still_there(session: AsyncSession, user_id: str, agent_names: Collection[str]) -> set[str]:
    """Those of these agents that have items in the database and still exist, although their deletion was begun.

    Only the deletion of an agent of the person's own is begun, never of a shared one.
    """
    from deerflow.persistence.memory_items import agents_with_items

    with_items = await session.run_sync(agents_with_items, user_id, agent_names)
    return await _owned(user_id, with_items) if with_items else set()


async def _owned(user_id: str, agent_names: Collection[str]) -> set[str]:
    from deerflow.persistence.agents import get_agent_store

    def ask() -> set[str]:
        store = get_agent_store()
        return {name for name in agent_names if store.owns(name, user_id=user_id)}

    return await asyncio.to_thread(ask)


async def _confirm_abandoned(session: AsyncSession, user_id: str, left: Mapping[str, str]) -> None:
    """Nobody said how these changes ended: each counts from when it began, as without a new name, so what was said since is not lost.

    *left*: the tokens, each with its agent. The items of one that is gone go; one that is still there keeps them.
    """
    staying = await _still_there(session, user_id, set(left.values()))
    gone = await _account_gone(session, user_id)
    for row in await _taken(session, left):
        if not gone:
            await _renew(session, row.user_id, row.agent_name, at=row.started_at)
            if row.agent_name not in staying:
                # Somebody may be making a new one meanwhile. What that conversation says is later than this.
                await _forget_items(session, row.user_id, row.agent_name, row.started_at)


async def _taken(session: AsyncSession, tokens: Collection[str]) -> list[Row]:
    """The changes with these tokens that nobody else has answered, answered now.

    All of them are taken before the main chat's row is. A transaction that held that
    row while asking for one of them would deadlock with whoever holds it.
    """
    pending, found = MemoryClearingPendingRow, []
    for token in sorted(tokens):
        statement = delete(pending).where(pending.token == token).returning(pending.user_id, pending.agent_name, pending.started_at)
        found.append((await session.execute(statement)).one_or_none())
    return [row for row in found if row is not None]


async def finish_deletion_in(session: AsyncSession, user_id: str, agent_name: str, since: datetime | None, thread_id: str | None = None) -> None:
    """An agent of this name is made and there is none. What an earlier one left goes, and what was said while this one is being made stays.

    *since*: when that began, or with *thread_id* the first run of that conversation if it is
    earlier. A deletion that nobody ended was made: it counts from when it began. Without one
    items can be left too, and go, but no deletion is recorded of which nothing is known. If it
    is not known when this began either, they stay.
    """
    from deerflow.persistence.memory_items import forget_before

    pending, run, name = MemoryClearingPendingRow, RunRow, memory_name(agent_name)
    gone = await _account_gone(session, user_id)
    asked = select(pending.token).where(pending.user_id == make_safe_user_id(user_id), pending.agent_name == name, pending.renews)
    taken = await _taken(session, (await session.scalars(asked)).all())
    if gone:
        return
    if thread_id is not None and (first := await session.scalar(select(type_coerce(func.min(run.created_at), UtcDateTime)).where(run.thread_id == thread_id))) is not None:
        since = min(since or first, first)
    if taken:
        deleted_at = max(row.started_at for row in taken)
        await _renew(session, user_id, name, at=deleted_at)
        await _forget_items(session, user_id, name, deleted_at)
    if since is not None:
        await session.run_sync(forget_before, user_id, name, since)
    # By a clock that is ahead the deletion can still be to come, and would refuse the runs of the new one.
    row, now = MemoryClearingRow, _now()
    await session.execute(update(row).where(row.user_id == make_safe_user_id(user_id), row.agent_name == name, row.one_cleared_at > now).values(one_cleared_at=now))


async def deletion_made_in(session: AsyncSession, user_id: str, agent_name: str) -> bool:
    """A custom agent was deleted, but a reader had answered for that already and may have found it still there. Its items go now, unless there is a new one of that name."""
    name = memory_name(agent_name)
    if not await _owned(user_id, {name}) and not await _account_gone(session, user_id):
        await _renew(session, user_id, name)
        await _forget_items(session, user_id, name)
        return True
    return False


async def withdraw_in(session: AsyncSession, token: str) -> None:
    """The change was not made.

    After ten minutes a reader may have confirmed it already. Then this changes
    nothing, and the memory keeps its new name.
    """
    await session.execute(delete(MemoryClearingPendingRow).where(MemoryClearingPendingRow.token == token))


async def keep_instance_names(session: AsyncSession, account_id: str, instance_ids: Collection[str]) -> None:
    """Note what the memories of these instances are called, before their rows go.

    Epoch 0 stands for an instance that has no memory of its own while somebody had one with it.
    """
    memory, row = AgentMemoryRow, MemoryClearingRow
    epochs = dict.fromkeys([name.removeprefix(WITH_SYNTH) for name in await session.scalars(select(row.agent_name).where(row.agent_name.in_([WITH_SYNTH + instance_id for instance_id in instance_ids])))], 0)
    epochs |= dict((await session.execute(select(memory.instance_id, memory.epoch).where(memory.instance_id.in_(instance_ids)))).tuples().all())
    for instance_id, epoch in epochs.items():
        session.add(InstanceMemoryNameLeftRow(account_id=account_id, instance_id=instance_id, epoch=epoch))
    await session.flush()


def instance_names(instance_id: str, epoch: int) -> tuple[InstanceMemoryName, ...]:
    """Every name an instance's memory has had up to this epoch, the newest first."""
    from deerflow.agents.memory.manager import InstanceMemoryName

    return tuple(InstanceMemoryName(instance_id, number) for number in range(epoch, 0, -1))


async def instance_names_so_far(session: AsyncSession, instance_id: str) -> tuple[MemoryName, ...]:
    """Every name the memory of an instance has had, the present one too, and those of what each person had with it."""
    from deerflow.agents.memory.manager import PersonInstanceMemoryName

    # Either side can exist alone. Only the instance's own row has no person.
    memory, row = AgentMemoryRow, MemoryClearingRow
    own = select(literal(None, String).label("person"), memory.epoch).where(memory.instance_id == instance_id)
    shared = select(row.user_id, row.number).where(row.agent_name == WITH_SYNTH + instance_id)
    epoch, names = 0, []
    for person, last in await session.execute(union_all(own, shared).order_by("person")):
        if person is None:
            epoch = last
        else:
            names.extend(PersonInstanceMemoryName(person, instance_id, number) for number in range(last, -1, -1))
    return instance_names(instance_id, epoch) + tuple(names)


async def everybodys_names_with(session: AsyncSession, instance_ids: Collection[str]) -> tuple[PersonInstanceMemoryName, ...]:
    """Every name of what anybody has had with one of these instances, the present ones too. People's rows outlive an instance."""
    row = MemoryClearingRow
    found = await session.execute(select(row.user_id, row.agent_name, row.number).where(row.agent_name.in_([WITH_SYNTH + instance_id for instance_id in instance_ids])).order_by(row.agent_name, row.user_id))
    return tuple(_name_of(user_id, agent_name, number) for user_id, agent_name, last in found for number in range(last, -1, -1))


def _name_of(person: str, agent_name: str, number: int) -> PersonMemoryName | PersonInstanceMemoryName:
    """The name of the memory that has this row."""
    from deerflow.agents.memory.manager import PersonInstanceMemoryName, PersonMemoryName

    if agent_name.startswith(WITH_SYNTH):
        return PersonInstanceMemoryName(person, agent_name.removeprefix(WITH_SYNTH), number)
    return PersonMemoryName(person, agent_name or None, number)


async def numbers_with(session: AsyncSession, user_id: str, instance_ids: Collection[str] | None = None) -> dict[str, int]:
    """The number of what this person has with each of these instances, or with any, that exists; 0 where they have nothing yet and it was asked for.

    Whether the person still has access makes no difference. Nothing is there for a deleted account.
    """
    row, synth = MemoryClearingRow, AgentInstanceRow
    theirs = and_(row.agent_name == literal(WITH_SYNTH) + synth.id, row.user_id == make_safe_user_id(user_id))
    gone = select(UserRow.id).where(UserRow.id == user_id, UserRow.released_at.is_not(None)).exists()
    asked = select(synth.id, func.coalesce(row.number, 0)).select_from(synth).join(row, theirs, isouter=instance_ids is not None).where(synth.status != "deleted", ~gone)
    if instance_ids is not None:
        asked = asked.where(synth.id.in_(instance_ids))
    return dict((await session.execute(asked.order_by(synth.id))).tuples().all())


async def instance_names_left(session: AsyncSession, account_id: str) -> tuple[InstanceMemoryName, ...]:
    """What ``keep_instance_names`` noted for this account."""
    from deerflow.agents.memory.manager import InstanceMemoryName

    left = InstanceMemoryNameLeftRow
    rows = await session.execute(select(left.instance_id, left.epoch).where(left.account_id == account_id).order_by(left.instance_id, left.epoch))
    return tuple(InstanceMemoryName(instance_id, epoch) for instance_id, epoch in rows)


def _asking(user_id: str, names: set[str] | None, *, of_account: bool = False) -> CompoundSelect:
    """The person's rows of both tables, or those of *names*, and with *of_account* whether the account was deleted."""
    done, pending = MemoryClearingRow, MemoryClearingPendingRow
    person = make_safe_user_id(user_id)
    of_done, of_pending = [done.user_id == person], [pending.user_id == person]
    if names is not None:
        of_done.append(done.agent_name.in_(names))
        of_pending.append(pending.agent_name.in_(names))
    # One statement, so that a confirmation cannot fall between the two tables.
    parts = [
        select(literal("done").label("kind"), done.cleared_at.label("at"), done.agent_name, done.number, literal(None, String).label("token"), false().label("renews")).where(*of_done),
        # Of the main chat's memory alone; the time in its row above holds for all of the person's.
        select(literal("main"), done.main_cleared_at, done.agent_name, literal(0), literal(None, String), false()).where(*of_done, done.agent_name == WHOLE, done.main_cleared_at.is_not(None)),
        select(literal("pending"), pending.started_at, pending.agent_name, literal(0), pending.token, pending.renews).where(*of_pending),
    ]
    if of_account:
        deleted = select(literal("deleted"), type_coerce(UserRow.released_at, UtcDateTime), literal(WHOLE), literal(0), literal(None, String), false())
        parts.append(deleted.where(UserRow.id == user_id, UserRow.released_at.is_not(None)))
    return union_all(*parts)


async def _rows_in(session: AsyncSession, user_id: str, names: set[str] | None, *, of_account: bool = False) -> Sequence[Row] | None:
    """What ``_asking`` finds; ``None`` once the account was deleted.

    A change that gives a new name and was left unanswered is confirmed here, by
    whoever reads it first, and everything is read again.
    """
    statement = _asking(user_id, names, of_account=of_account)
    rows = (await session.execute(statement)).all()
    abandoned = _now() - UNDER_WAY_FOR
    left = {row.token: row.agent_name for row in rows if row.renews and row.at <= abandoned}
    if left and not _is_deleted(rows):
        # Once: what runs out meanwhile is the next reader's, as the main chat's row is held now.
        await _confirm_abandoned(session, user_id, left)
        rows = (await session.execute(statement)).all()
    return None if _is_deleted(rows) else rows


def _is_deleted(rows: Sequence[Row]) -> bool:
    return any(row.kind == "deleted" for row in rows)


def _clearing(rows: Sequence[Row], names: set[str]) -> Clearing:
    """What the rows of *names* say."""
    rows = [row for row in rows if row.agent_name in names and (row.kind != "main" or names == {WHOLE})]
    abandoned = _now() - UNDER_WAY_FOR
    under_way = any(row.kind == "pending" and row.at > abandoned for row in rows)
    counted = [row.at for row in rows if row.at is not None and (row.kind != "pending" or row.at <= abandoned)]
    return Clearing(max(counted, default=None), under_way)


def _numbers(rows: Sequence[Row], *, with_synths: bool = False) -> dict[str, int]:
    """The number of the main chat's memory and of each custom agent's, and *with_synths* of what the person has with each of those."""
    return {row.agent_name: row.number for row in rows if row.kind == "done" and (with_synths or not row.agent_name.startswith(WITH_SYNTH))}


async def read_in(session: AsyncSession, user_id: str, agent_name: str | None = None, *, of_account: bool = False) -> Clearing | None:
    """What holds for one memory, read in *session*; with *of_account*, ``None`` once the account was deleted."""
    names = {WHOLE, memory_name(agent_name)}
    rows = await _rows_in(session, user_id, names, of_account=of_account)
    return None if rows is None else _clearing(rows, names)


def read_now(session: Session, user_id: str, agent_name: str | None = None) -> Clearing | None:
    """``read_in`` with *of_account* on a synchronous session. A change left unanswered counts without being confirmed."""
    names = {WHOLE, memory_name(agent_name)}
    rows = session.execute(_asking(user_id, names, of_account=True)).all()
    return None if _is_deleted(rows) else _clearing(rows, names)


class MemoryClearings:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def record(self, user_id: str, agent_name: str | None = None) -> None:
        async with self._sf() as session, session.begin():
            await record_in(session, user_id, agent_name)

    async def renew(self, user_id: str, agent_name: str | None = None, *, empty_rows: bool = False) -> None:
        async with self._sf() as session, session.begin():
            if not empty_rows:
                await renew_in(session, user_id, agent_name)
            elif not await _account_gone(session, user_id):
                from deerflow.agents.memory.database_storage import clear_rows

                await session.run_sync(clear_rows, user_id, agent_name)

    async def begin(self, user_id: str, agent_name: str | None = None, *, renews: bool = False) -> str:
        async with self._sf() as session, session.begin():
            return await begin_in(session, user_id, agent_name, renews=renews)

    async def confirm(self, token: str) -> bool:
        async with self._sf() as session, session.begin():
            return await confirm_in(session, token)

    async def deletion_made(self, user_id: str, agent_name: str) -> bool:
        async with self._sf() as session, session.begin():
            return await deletion_made_in(session, user_id, agent_name)

    async def finish_deletion(self, user_id: str, agent_name: str, since: datetime | None, thread_id: str | None = None) -> None:
        async with self._sf() as session, session.begin():
            await finish_deletion_in(session, user_id, agent_name, since, thread_id)

    async def withdraw(self, token: str) -> None:
        async with self._sf() as session, session.begin():
            await withdraw_in(session, token)

    async def read(self, user_id: str, agent_name: str | None = None, *, of_account: bool = False) -> Clearing | None:
        """What holds for the memory of *agent_name*, or of the main chat without one; with *of_account*, ``None`` once the account was deleted."""
        async with self._sf() as session, session.begin():
            return await read_in(session, user_id, agent_name, of_account=of_account)

    async def names(self, user_id: str, agent_name: str | None = None, *, write: bool = True, of_account: bool = False) -> MemoryState | None:
        """``read``, and what the memory is called; with *of_account*, ``None`` once the account was deleted.

        A custom agent gets its row before anything is written under its name (*write*),
        so that clearing the whole memory renews that name too. Whoever only reads leaves
        no row. After the row is made everything is read again: a clearing of the whole
        memory may have come in between, and only the second answer shows it.
        """
        from deerflow.agents.memory.manager import PersonMemoryName

        person, name = make_safe_user_id(user_id), memory_name(agent_name)
        # The main chat reads what every agent is called.
        asked = {WHOLE, name} if name else None
        rows = await self._rows(user_id, asked, of_account=of_account)
        if rows is not None and write and name and not any(row.kind == "done" and row.agent_name == name for row in rows):
            async with self._sf() as session, session.begin() as transaction:
                await _hold_main_chat(session, person)
                statement = _insert(session)(MemoryClearingRow).values(user_id=person, agent_name=name)
                await session.execute(statement.on_conflict_do_nothing(index_elements=["user_id", "agent_name"]))
                if of_account and await session.scalar(select(UserRow.released_at).where(UserRow.id == user_id)) is not None:
                    # Deleted since the read: a row made now might stay for good.
                    await transaction.rollback()
                    return None
            rows = await self._rows(user_id, asked, of_account=of_account)
        if rows is None:
            return None
        numbers = _numbers(rows)
        own = PersonMemoryName(person, name or None, numbers.get(name, 0))
        others = () if name else tuple(PersonMemoryName(person, agent, numbers[agent]) for agent in sorted(numbers) if agent)
        return MemoryState(*_clearing(rows, {WHOLE, name}), own, (own, *others))

    async def names_so_far(self, user_id: str, agent_name: str | None = None, *, current: bool = False) -> tuple[PersonMemoryName | PersonInstanceMemoryName, ...]:
        """Every earlier name of one custom agent's memory, or without *agent_name* of the whole memory; with *current*, those in use too.

        The whole memory includes what the person has with each synth. The newest of each memory
        come first: what is left is most often there, and a removal may be cut short.
        """
        person, name = make_safe_user_id(user_id), memory_name(agent_name)
        rows = await self._rows(user_id, {name} if name else None)
        numbers = {name: 0} | _numbers(rows, with_synths=True)
        ages = [(numbers[agent] - number, agent, number) for agent in numbers for number in range(numbers[agent] + current)]
        return tuple(_name_of(person, agent, number) for _, agent, number in sorted(ages))

    async def _rows(self, user_id: str, names: set[str] | None, *, of_account: bool = False) -> Sequence[Row] | None:
        async with self._sf() as session, session.begin():
            return await _rows_in(session, user_id, names, of_account=of_account)
