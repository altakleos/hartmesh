"""When a person's memory was last cleared, whatever backend holds it.

``agent_name`` ``""`` is the whole memory, which covers the main chat and every
custom agent; a custom agent's own row covers that agent alone. A row without a
time records no clearing. ``user_id`` is kept as the person's folder is named
(``make_safe_user_id``), whichever form a caller has. The time of a row never goes
back. Every process reads the rows; nobody caches them.

``record`` is for a memory that is cleared now. ``begin``, then ``confirm`` or
``withdraw``, is for a change that may clear it, where the change and its record
must be one step for whoever saves meanwhile. ``read`` says what a memory may
still learn, ``read_in`` the same in a session the caller has open.

The rows go with their account (``app/gateway/account_data/register.py``). A
synth's clearing is a column of its memory row instead
(``agent_instance_memory.cleared_at``).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from sqlalchemy import Index, PrimaryKeyConstraint, String, delete, literal, or_, select, type_coerce, union_all
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.config.paths import make_safe_user_id
from deerflow.persistence.base import Base
from deerflow.persistence.clock import UtcDateTime
from deerflow.persistence.user.model import UserRow

WHOLE = ""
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


class MemoryClearingPendingRow(Base):
    """One import or deletion of an agent that is under way."""

    __tablename__ = "memory_clearings_pending"
    __table_args__ = (Index("ix_memory_clearings_pending_user", "user_id", "agent_name"),)

    token: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(255))
    agent_name: Mapped[str] = mapped_column(String(255))
    started_at: Mapped[datetime] = mapped_column(UtcDateTime)


class Clearing(NamedTuple):
    """*cleared_at*: what was said up to then is forgotten; None: never cleared.

    *under_way*: a change is being made and it is not known yet what counts.
    """

    cleared_at: datetime | None
    under_way: bool


def memory_name(agent_name: str | None) -> str:
    """The one spelling of a memory in these tables, whatever a request's spelling."""
    name = (agent_name or WHOLE).lower()
    return WHOLE if name == _MAIN_CHAT else name


def _now() -> datetime:
    return datetime.now(UTC)


async def _keep_latest(session: AsyncSession, user_id: str, agent_name: str, not_before: datetime | None = None) -> None:
    insert = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(MemoryClearingRow).values(user_id=user_id, agent_name=agent_name, cleared_at=max(_now(), not_before) if not_before else _now())
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=["user_id", "agent_name"],
            set_={"cleared_at": statement.excluded.cleared_at},
            where=or_(MemoryClearingRow.cleared_at.is_(None), MemoryClearingRow.cleared_at < statement.excluded.cleared_at),
        )
    )


async def read_in(session: AsyncSession, user_id: str, agent_name: str | None = None, *, of_account: bool = False) -> Clearing | None:
    """What holds for one memory, read in *session*; with *of_account*, ``None`` once the account was deleted."""
    done, pending, names = MemoryClearingRow, MemoryClearingPendingRow, {WHOLE, memory_name(agent_name)}
    person = make_safe_user_id(user_id)
    # One statement, so that a confirmation cannot fall between the two tables.
    parts = [
        select(literal("done").label("kind"), done.cleared_at.label("at")).where(done.user_id == person, done.agent_name.in_(names)),
        select(literal("pending"), pending.started_at).where(pending.user_id == person, pending.agent_name.in_(names)),
    ]
    if of_account:
        parts.append(select(literal("deleted"), type_coerce(UserRow.released_at, UtcDateTime)).where(UserRow.id == user_id, UserRow.released_at.is_not(None)))
    rows = (await session.execute(union_all(*parts))).all()
    if any(row.kind == "deleted" for row in rows):
        return None
    abandoned = _now() - UNDER_WAY_FOR
    under_way = any(row.kind == "pending" and row.at > abandoned for row in rows)
    counted = [row.at for row in rows if row.at is not None and (row.kind == "done" or row.at <= abandoned)]
    return Clearing(max(counted, default=None), under_way)


class MemoryClearings:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def record(self, user_id: str, agent_name: str | None = None) -> None:
        """The memory is cleared now; without *agent_name*, the whole of it."""
        async with self._sf() as session, session.begin():
            await _keep_latest(session, make_safe_user_id(user_id), memory_name(agent_name))

    async def begin(self, user_id: str, agent_name: str | None = None) -> str:
        """A change starts that may clear the memory; the token answers for it."""
        token = uuid.uuid4().hex
        async with self._sf() as session, session.begin():
            session.add(MemoryClearingPendingRow(token=token, user_id=make_safe_user_id(user_id), agent_name=memory_name(agent_name), started_at=_now()))
        return token

    async def confirm(self, token: str) -> None:
        """The change was made: the memory counts as cleared now, and never from before it began. A token answered before changes nothing."""
        pending = MemoryClearingPendingRow
        async with self._sf() as session, session.begin():
            found = (await session.execute(delete(pending).where(pending.token == token).returning(pending.user_id, pending.agent_name, pending.started_at))).one_or_none()
            if found is not None:
                await _keep_latest(session, found.user_id, found.agent_name, found.started_at)

    async def withdraw(self, token: str) -> None:
        """The change was not made."""
        async with self._sf() as session, session.begin():
            await session.execute(delete(MemoryClearingPendingRow).where(MemoryClearingPendingRow.token == token))

    async def read(self, user_id: str, agent_name: str | None = None) -> Clearing:
        """What holds for the memory of *agent_name*, or of the main chat without one."""
        async with self._sf() as session:
            return await read_in(session, user_id, agent_name)
