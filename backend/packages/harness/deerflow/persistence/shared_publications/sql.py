"""SQLAlchemy-backed publication records for the Shared area.

By default methods own short-lived sessions. Host settlement may explicitly
borrow one active transaction: every read/write uses it and no method commits,
rolls back or closes it. Rows are amended, never deleted; removal is a second fact.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.access import files as files_access
from deerflow.persistence.shared_publications.model import SharedPublicationRow
from deerflow.utils.time import coerce_iso


def _folder_of(path: str) -> str:
    """The folder a published path sits in, relative to the Shared root; ``""`` at the root."""
    return path.rsplit("/", 1)[0] if "/" in path else ""


class SharedPublicationRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], *, session: AsyncSession | None = None) -> None:
        self._sf = session_factory
        self._borrowed = session

    @asynccontextmanager
    async def _session(self):
        if self._borrowed is not None:
            if not self._borrowed.in_transaction() or not self._borrowed.is_active:
                raise ValueError("A borrowed publication session requires an active transaction")
            yield self._borrowed
            return
        async with self._sf() as session:
            yield session

    async def _persist(self, session, row):
        if self._borrowed is not None:
            await session.flush()
        else:
            await session.commit()
        await session.refresh(row)

    @staticmethod
    def _row_to_dict(row: SharedPublicationRow) -> dict:
        d = row.to_dict()
        for key in ("published_at", "removed_at"):
            value = d.get(key)
            if isinstance(value, datetime):
                # SQLite drops tzinfo on read; ``coerce_iso`` returns the
                # value as tz-aware ISO text.
                d[key] = coerce_iso(value)
        return d

    async def record_publication(
        self,
        *,
        path: str,
        size: int,
        sha256: str,
        published_by: str,
        from_thread_id: str | None,
        from_path: str | None,
        publication_id: str | None = None,
        replaces: tuple[str, ...] = (),
    ) -> dict:
        """Record that *published_by* put these bytes at *path*."""
        row = SharedPublicationRow(
            publication_id=publication_id or str(uuid.uuid4()),
            path=path,
            size=size,
            sha256=sha256,
            published_by=published_by,
            published_at=datetime.now(UTC),
            from_thread_id=from_thread_id,
            from_path=from_path,
        )
        async with self._session() as session:
            if replaces:
                if from_thread_id is not None or from_path is None:
                    raise ValueError("Only a personal source can replace its published copies")
                query = (
                    select(SharedPublicationRow)
                    .where(
                        SharedPublicationRow.publication_id.in_(replaces),
                        files_access.published_by(SharedPublicationRow, published_by),
                        SharedPublicationRow.from_path == from_path,
                        SharedPublicationRow.from_thread_id.is_(None),
                        SharedPublicationRow.removed_at.is_(None),
                    )
                    .order_by(SharedPublicationRow.publication_id)
                    .with_for_update()
                )
                originals = list((await session.scalars(query)).all())
                if len(originals) != len(replaces):
                    raise ValueError("One of the previous publications changed")
                for original in originals:
                    original.removed_by = published_by
                    original.removed_at = row.published_at
            session.add(row)
            from deerflow.spaces.workflows import mark_effect

            mark_effect()
            await self._persist(session, row)
            return self._row_to_dict(row)

    async def live_publication(self, path: str) -> dict | None:
        """The record of what is at *path* now: the latest publication not yet removed."""
        async with self._session() as session:
            stmt = select(SharedPublicationRow).where(SharedPublicationRow.path == path, SharedPublicationRow.removed_at.is_(None)).order_by(SharedPublicationRow.published_at.desc())
            row = (await session.execute(stmt)).scalars().first()
            return None if row is None else self._row_to_dict(row)

    async def publication(self, publication_id: str) -> dict | None:
        """Read one identity including its removal outcome for staging recovery."""
        async with self._session() as session:
            row = await session.get(SharedPublicationRow, publication_id)
            return None if row is None else self._row_to_dict(row)

    async def live_publications_holding(self, sha256: str, *, folder: str) -> list[dict]:
        """Every live publication of exactly these bytes in *folder* (``""`` for the root), earliest first.

        This is what makes publishing the same thing twice land once: the
        route asks before it copies, and checks each answer against the
        disk, because a record whose file an operator replaced by hand must
        not hide a later, intact copy. The same bytes in another folder are
        another publication; a removed one no longer counts.
        """
        async with self._session() as session:
            stmt = select(SharedPublicationRow).where(SharedPublicationRow.sha256 == sha256, SharedPublicationRow.removed_at.is_(None)).order_by(SharedPublicationRow.published_at.asc())
            rows = (await session.execute(stmt)).scalars().all()
        return [self._row_to_dict(row) for row in rows if _folder_of(row.path) == folder]

    async def live_personal_sources(self, publisher_id: str, sources: list[str]) -> list[dict]:
        """Newest first, for this person's personal paths only."""
        if not sources:
            return []
        async with self._session() as session:
            statement = (
                select(SharedPublicationRow)
                .where(
                    files_access.published_by(SharedPublicationRow, publisher_id),
                    SharedPublicationRow.from_path.in_(sources),
                    SharedPublicationRow.from_thread_id.is_(None),
                    SharedPublicationRow.removed_at.is_(None),
                )
                .order_by(SharedPublicationRow.published_at.desc(), SharedPublicationRow.publication_id.desc())
            )
            return [self._row_to_dict(row) for row in (await session.scalars(statement)).all()]

    async def live_by_source(self, source: str, *, limit: int, before: dict | None = None) -> list[dict]:
        async with self._session() as session:
            stmt = (
                select(SharedPublicationRow)
                .where(SharedPublicationRow.removed_at.is_(None), SharedPublicationRow.from_path == source)
                .order_by(SharedPublicationRow.published_at.desc(), SharedPublicationRow.publication_id.desc())
                .limit(limit)
            )
            if before:
                stamp = datetime.fromisoformat(before["published_at"])
                stmt = stmt.where(tuple_(SharedPublicationRow.published_at, SharedPublicationRow.publication_id) < (stamp, before["publication_id"]))
            return [self._row_to_dict(row) for row in (await session.scalars(stmt)).all()]

    async def live_by_publisher(self, publisher: str, *, source: str, thread_id: str | None = None) -> list[dict]:
        """The publisher's live conversation records, newest first."""
        stmt = select(SharedPublicationRow).where(
            SharedPublicationRow.removed_at.is_(None),
            files_access.published_by(SharedPublicationRow, publisher),
            SharedPublicationRow.from_path == source,
            SharedPublicationRow.from_thread_id.is_not(None),
        )
        if thread_id is not None:
            stmt = stmt.where(SharedPublicationRow.from_thread_id == thread_id)
        stmt = stmt.order_by(SharedPublicationRow.published_at.desc(), SharedPublicationRow.publication_id.desc())
        async with self._session() as session:
            return [self._row_to_dict(row) for row in (await session.scalars(stmt)).all()]

    async def live_publications(self, *, paths: list[str] | None = None, from_thread_id: str | None = None) -> dict[str, dict]:
        """Live publications keyed by path, optionally filtered to known paths or one conversation."""
        if paths is not None and not paths:
            return {}
        async with self._session() as session:
            stmt = select(SharedPublicationRow).where(SharedPublicationRow.removed_at.is_(None)).order_by(SharedPublicationRow.published_at.asc())
            if paths is not None:
                stmt = stmt.where(SharedPublicationRow.path.in_(paths))
            if from_thread_id is not None:
                stmt = stmt.where(SharedPublicationRow.from_thread_id == from_thread_id)
            rows = (await session.execute(stmt)).scalars().all()
        # A path published twice without a removal in between is a directory
        # the record did not see change; the latest word wins.
        return {row.path: self._row_to_dict(row) for row in rows}

    async def record_removal(self, publication_id: str, *, removed_by: str) -> dict | None:
        """Mark the publication *publication_id* removed by *removed_by*; the row stays.

        Addressed by id, not by path: a publish that claims the same name
        between the caller's read and this write would otherwise have its own
        fresh row marked removed, leaving the new file live with no live
        record and the original row live forever.
        """
        async with self._session() as session:
            stmt = select(SharedPublicationRow).where(SharedPublicationRow.publication_id == publication_id, SharedPublicationRow.removed_at.is_(None))
            row = (await session.execute(stmt)).scalars().first()
            if row is None:
                return None
            row.removed_by = removed_by
            row.removed_at = datetime.now(UTC)
            from deerflow.spaces.workflows import mark_effect

            mark_effect()
            await self._persist(session, row)
            return self._row_to_dict(row)
