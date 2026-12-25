"""Reads and writes of a person's new chat rows.

Every write takes the person's account first and holds it to the end of its
transaction. So the writes of one person follow one another, and a report that
arrives late stores nothing for an account that was released or turned off.
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from deerflow.config.starter_catalog import MAX_DAYS
from deerflow.persistence.first_page.model import FirstPageRow
from deerflow.persistence.user.access import disabled_at
from deerflow.persistence.user.model import UserRow

#: Written by the upgrade for each account that already had a reply.
BEFORE = "before"
COMPANY_AWAY = "company:away"


@dataclass(frozen=True)
class KeptRow:
    days: tuple[str, ...]
    used_at: datetime | None
    settled_at: datetime | None = None


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


class FirstPageRepository:
    def __init__(self, sessions):
        self.sessions = sessions

    async def rows(self, user_id: str) -> dict[str, KeptRow]:
        async with self.sessions() as session:
            found = await session.scalars(select(FirstPageRow).where(FirstPageRow.user_id == user_id))
            return {row.key: KeptRow(tuple(row.days), _aware(row.used_at), _aware(row.settled_at)) for row in found}

    @asynccontextmanager
    async def _held(self, user_id: str):
        """A transaction that holds the person's account: the session, or None where nothing may be stored."""
        async with self.sessions() as session, session.begin():
            if session.get_bind().dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
            # Not the shared lock of work that only begins: two writes of one person
            # must not read the same days. It leaves rows that point here free.
            account = await session.get(UserRow, user_id, with_for_update={"key_share": True}, populate_existing=True)
            stays = account is not None and account.released_at is None and await disabled_at(session, account) is None
            yield session if stays else None

    @staticmethod
    async def _row(session: AsyncSession, user_id: str, key: str) -> FirstPageRow:
        row = await session.get(FirstPageRow, (user_id, key))
        if row is None:
            row = FirstPageRow(user_id=user_id, key=key, days=[])
            session.add(row)
        return row

    async def seen(self, user_id: str, day: date, keys: Iterable[str]) -> bool:
        """Count *day* for each row, once."""
        stamp = day.isoformat()
        async with self._held(user_id) as session:
            if session is None:
                return False
            for key in set(keys):
                row = await self._row(session, user_id, key)
                if stamp not in row.days and len(row.days) < MAX_DAYS:
                    row.days = [*row.days, stamp]
            return True

    async def use(self, user_id: str, keys: Iterable[str]) -> bool:
        """Mark each row used. The first time stands."""
        now = datetime.now(UTC)
        async with self._held(user_id) as session:
            if session is None:
                return False
            for key in set(keys):
                row = await self._row(session, user_id, key)
                row.used_at = row.used_at or now
            return True

    async def put_away(self, user_id: str) -> bool:
        async with self._held(user_id) as session:
            if session is None:
                return False
            await self._row(session, user_id, COMPANY_AWAY)
            return True

    async def bring_back(self, user_id: str) -> bool:
        async with self._held(user_id) as session:
            if session is None:
                return False
            await session.execute(delete(FirstPageRow).where(FirstPageRow.user_id == user_id, FirstPageRow.key == COMPANY_AWAY))
            return True

    async def settle(self, user_id: str, keys: Iterable[str]) -> bool:
        """The first list shown to somebody from before the upgrade: what it offers counts as used then.

        Only once, so that a row added later is new to them too. Somebody
        without the upgrade's mark is left alone.
        """
        async with self._held(user_id) as session:
            if session is None:
                return False
            mark = await session.get(FirstPageRow, (user_id, BEFORE))
            if mark is None or mark.settled_at is not None:
                return True
            for key in set(keys):
                row = await self._row(session, user_id, key)
                row.used_at = row.used_at or mark.used_at
            mark.settled_at = datetime.now(UTC)
            return True
