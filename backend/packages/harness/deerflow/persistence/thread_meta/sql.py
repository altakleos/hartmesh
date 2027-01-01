"""SQLAlchemy-backed thread metadata repository."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import and_, case, column, func, or_, select, table, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased
from sqlalchemy.orm.attributes import flag_modified

from deerflow.access import conversations as conversations_access
from deerflow.persistence.json_compat import json_match
from deerflow.persistence.thread_meta.base import PROJECT_FILTER_UNSET, THREAD_ARCHIVED_METADATA_KEY, THREAD_PINNED_METADATA_KEY, THREAD_PROJECT_METADATA_KEY, InvalidMetadataFilterError, ThreadMetaStore, _ProjectFilterUnset
from deerflow.persistence.thread_meta.beginning import OLD, Beginning, conversation_began, shared_source
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_meta.terminal import TerminalRoot, terminal_roots
from deerflow.runtime.user_context import AUTO, DEFAULT_USER_ID, _AutoSentinel, resolve_user_id
from deerflow.utils.time import coerce_iso

logger = logging.getLogger(__name__)


class ThreadMetaRepository(ThreadMetaStore):
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], *, instance_authority=None) -> None:
        self._sf = session_factory
        self.instance_authority = instance_authority

    async def _scope(self, user_id, *, assignments=True, include_synths=True):
        if self.instance_authority is not None:
            return await self.instance_authority.clause(user_id, assignments=assignments, include_synths=include_synths)
        return conversations_access.owned_by(ThreadMetaRow, user_id)

    def own_marks(self, user_id):
        """Pin and archive of a synth's thread are each person's own, on their participant row.

        For a query of ``threads_meta``: whether the thread is a synth's, the
        caller's ``pinned`` and ``archived``, and the outer join that reads them;
        None when nobody's own marks apply. The thread's stored keys are not
        read for a synth's thread.
        """
        if user_id is None or getattr(self.instance_authority, "instances", None) is None:
            return None
        from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow

        mine = AgentConversationParticipantRow
        bound = select(AgentConversationRow.thread_id).where(AgentConversationRow.thread_id == ThreadMetaRow.thread_id).correlate(ThreadMetaRow).exists()
        return SimpleNamespace(bound=bound, pinned=mine.pinned, archived=mine.archived, table=mine, on=and_(mine.thread_id == ThreadMetaRow.thread_id, conversations_access.owned_by(mine, user_id)))

    @staticmethod
    def with_own_marks(record, bound, pinned, archived):
        """The record as the caller sees it: a synth's thread carries their own two values."""
        if bound:
            record["metadata"] = {**record.get("metadata", {}), THREAD_PINNED_METADATA_KEY: pinned is True or pinned == 1, THREAD_ARCHIVED_METADATA_KEY: archived is True or archived == 1}
        return record

    def _flag(self, marks, key, own):
        stored = json_match(ThreadMetaRow.metadata_json, key, True)
        if marks is None:
            return case((stored, 1), else_=0)
        return case((and_(marks.bound, own.is_(True)), 1), (and_(~marks.bound, stored), 1), else_=0)

    async def _own(self, session, thread_id, user_id):
        """The caller's own (pinned, archived) of a synth's thread; None for any other thread."""
        if self.own_marks(user_id) is None:
            return None
        from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow

        if await session.get(AgentConversationRow, thread_id) is None:
            return None
        row = await session.get(AgentConversationParticipantRow, (thread_id, user_id), populate_existing=True)
        return (row is not None and row.pinned is True, row is not None and row.archived is True)

    @staticmethod
    def _row_to_dict(row: ThreadMetaRow) -> dict[str, Any]:
        d = row.to_dict(exclude={"began_at", "began_as", "created_for_schedule"})
        d["metadata"] = dict(d.pop("metadata_json", None) or {})
        project_id = d.pop("project_id", None)
        if project_id is not None:
            d["metadata"][THREAD_PROJECT_METADATA_KEY] = project_id
        for key in ("created_at", "updated_at"):
            val = d.get(key)
            if isinstance(val, datetime):
                # SQLite drops tzinfo despite ``DateTime(timezone=True)``;
                # ``coerce_iso`` normalizes naive values as UTC so the wire format always carries tz.
                d[key] = coerce_iso(val)
        return d

    async def create(
        self,
        thread_id: str,
        *,
        assistant_id: str | None = None,
        user_id: str | None | _AutoSentinel = AUTO,
        display_name: str | None = None,
        metadata: dict | None = None,
        project_id: str | None = None,
        beginning: Beginning | None = None,
        created_for_schedule: str | None = None,
        admission=None,
    ) -> dict:
        # Auto-resolve user_id from contextvar when AUTO; explicit None
        # creates an orphan row (used by migration scripts).
        resolved_user_id = resolve_user_id(user_id, method_name="ThreadMetaRepository.create")
        now = datetime.now(UTC)
        async with self._sf() as session:
            if session.get_bind().dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
            if project_id is not None:
                from deerflow.persistence.projects import ProjectNotAssignableError
                from deerflow.persistence.projects.model import ProjectRow

                # Lock the project row (FOR UPDATE on Postgres; the clause
                # renders nothing on SQLite) so a concurrent
                # ProjectRepository.delete — which holds the same lock across
                # its membership-clear and DELETE — either commits first (this
                # read then finds no row) or waits for this transaction.
                # RFC v2 §14.14: no dangling ``threads_meta.project_id``.
                locked = await session.scalar(
                    select(ProjectRow.id)
                    .where(
                        ProjectRow.id == project_id,
                        conversations_access.owned_by(ProjectRow, resolved_user_id),
                        ProjectRow.status == "active",
                    )
                    .with_for_update()
                )
                if locked is None:
                    raise ProjectNotAssignableError(project_id)
            row = ThreadMetaRow(
                thread_id=thread_id,
                incarnation=uuid.uuid4().hex,
                created_for_schedule=created_for_schedule,
                assistant_id=assistant_id,
                user_id=resolved_user_id,
                display_name=display_name,
                status="idle",
                metadata_json=metadata or {},
                project_id=project_id,
                created_at=now,
                updated_at=now,
            )
            if beginning is not None:
                row.began_as = beginning.kind
                row.began_at = await self._began(session, beginning, resolved_user_id)
            from deerflow.persistence.agent_instances.model import AgentConversationRow

            if self.instance_authority is not None and await session.get(AgentConversationRow, thread_id) is not None:
                from deerflow.agent_instances.contract import AgentDenied

                raise AgentDenied("Conversation identity cannot be reused")
            session.add(row)
            await session.flush()
            if admission is not None:
                await admission(session, row)
            # A refresh after commit could observe a replacement incarnation.
            created = self._row_to_dict(row)
            await session.commit()
            return created

    async def _began(self, session, beginning: Beginning, user_id: str | None) -> datetime:
        if beginning.at is not None:
            return datetime.fromisoformat(beginning.at) if isinstance(beginning.at, str) else beginning.at
        if beginning.publication is not None:
            return await conversation_began(session, shared_source(beginning.publication))
        if beginning.source is None:
            return OLD
        usable = []
        # A side chat's source is named by the client; a branch's was admitted with the request.
        if beginning.kind == "side_chat" and user_id is not None:
            usable.append(self._usable_by(user_id))
        return await conversation_began(session, beginning.source, *usable)

    def _usable_by(self, user_id: str):
        """The conversations this person may use, as one condition: what is not theirs reads as absent."""
        if self.instance_authority is not None:
            return self.instance_authority.usable_by(user_id)
        return conversations_access.owned_by(ThreadMetaRow, user_id)

    async def take_beginning(self, thread_id: str, beginning: Beginning, *, user_id: str | None = None) -> None:
        """Record ``beginning`` for a conversation that already has its row; it never moves it forward."""
        mine = func.coalesce(ThreadMetaRow.began_at, ThreadMetaRow.created_at)
        async with self._sf() as session:
            began = await self._began(session, beginning, user_id)
            started_as = {} if beginning.kind is None else {"began_as": beginning.kind}
            # Nothing is written where the record would stay as it is.
            moves = mine > began
            changes = moves if beginning.kind is None else or_(moves, ThreadMetaRow.began_as.is_distinct_from(beginning.kind))
            await session.execute(
                update(ThreadMetaRow)
                .where(ThreadMetaRow.thread_id == thread_id, changes)
                .values(**started_as, began_at=case((mine > began, began), else_=ThreadMetaRow.began_at), updated_at=ThreadMetaRow.__table__.c.updated_at)
                .execution_options(synchronize_session=False)
            )
            await session.commit()

    async def take_beginning_of(self, thread_id: str, source_thread_id: str) -> bool:
        source = aliased(ThreadMetaRow)
        of_source = select(source.thread_id).where(source.thread_id == source_thread_id)
        began = of_source.with_only_columns(func.coalesce(source.began_at, source.created_at)).scalar_subquery()
        mine = func.coalesce(ThreadMetaRow.began_at, ThreadMetaRow.created_at)
        # One statement, so a read never moves the beginning forward. It changes no
        # value where the reader is already the older of the two, and no activity.
        stmt = (
            update(ThreadMetaRow)
            .where(ThreadMetaRow.thread_id == thread_id, of_source.exists())
            .values(began_at=case((mine > began, began), else_=ThreadMetaRow.began_at), updated_at=ThreadMetaRow.__table__.c.updated_at)
            .execution_options(synchronize_session=False)
        )
        async with self._sf() as session:
            result = await session.execute(stmt)
            await session.commit()
            return result.rowcount == 1

    async def claim_unowned(self, thread_id: str, owner: str) -> bool:
        if self.instance_authority is not None and await self.instance_authority.binding(thread_id) is not None:
            return False
        claim_target = table(
            ThreadMetaRow.__tablename__,
            column(ThreadMetaRow.thread_id.key),
            column(ThreadMetaRow.user_id.key),
        )
        async with self._sf() as session:
            result = await session.execute(
                update(claim_target)
                .where(
                    claim_target.c.thread_id == thread_id,
                    conversations_access.owned_by(claim_target.c, None),
                )
                .values(user_id=owner)
            )
            await session.commit()
            return result.rowcount > 0

    async def set_project(
        self,
        thread_id: str,
        project_id: str | None,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
    ) -> bool:
        if self.instance_authority is not None and await self.instance_authority.binding(thread_id) is not None:
            return False
        resolved_user_id = resolve_user_id(user_id, method_name="ThreadMetaRepository.set_project")
        from deerflow.persistence.projects.model import ProjectRow

        async with self._sf() as session:
            if session.get_bind().dialect.name == "sqlite":
                # Read-then-write transaction: take the write lock up front
                # (create() precedent) so a concurrent writer cannot
                # interleave between the project check and the UPDATE.
                await session.execute(text("BEGIN IMMEDIATE"))
            if project_id is not None:
                # Lock the project row (FOR UPDATE on Postgres; the clause
                # renders nothing on SQLite) so a concurrent
                # ProjectRepository.delete — which holds the same lock across
                # its membership-clear and DELETE — either commits first (this
                # read then finds no row) or waits for this transaction.
                # RFC v2 §14.14: no dangling ``threads_meta.project_id``.
                locked = await session.scalar(
                    select(ProjectRow.id)
                    .where(
                        ProjectRow.id == project_id,
                        conversations_access.owned_by(ProjectRow, resolved_user_id),
                        ProjectRow.status == "active",
                    )
                    .with_for_update()
                )
                if locked is None:
                    await session.commit()
                    return False
            stmt = (
                update(ThreadMetaRow)
                .where(ThreadMetaRow.thread_id == thread_id)
                .values(
                    project_id=project_id,
                    # Explicit self-assignment: satisfies the column so the
                    # ``onupdate`` hook does not bump recency (pin precedent, G5).
                    updated_at=ThreadMetaRow.__table__.c.updated_at,
                )
            )
            if resolved_user_id is not None:
                stmt = stmt.where(await self._scope(resolved_user_id))
            result = await session.execute(stmt)
            await session.commit()
            return result.rowcount > 0

    async def get(
        self,
        thread_id: str,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
    ) -> dict | None:
        resolved_user_id = resolve_user_id(user_id, method_name="ThreadMetaRepository.get")
        async with self._sf() as session:
            row = await session.get(ThreadMetaRow, thread_id)
            if row is None:
                return None
            # Enforce owner filter unless explicitly bypassed (user_id=None).
            if not await self._check_ownership(session, thread_id, resolved_user_id):
                return None
            own = await self._own(session, thread_id, resolved_user_id)
            return self.with_own_marks(self._row_to_dict(row), own is not None, *(own or (None, None)))

    async def check_access(self, thread_id: str, user_id: str, *, require_existing: bool = False) -> bool:
        """Check if ``user_id`` has access to ``thread_id``.

        A row gives access to its owner alone: one without an owner (from
        before there were accounts) gives it to nobody. A missing row is the
        caller's question, answered with ``not require_existing``; it does not
        say that nothing of the thread is saved. The Gateway asks both, and who
        wrote an unowned thread, in ``app.gateway.unowned_chats``.
        """
        if self.instance_authority is not None and await self.instance_authority.binding(thread_id) is not None:
            from deerflow.spaces.contract import PrincipalRef

            return await self.instance_authority.allowed(actor=PrincipalRef("human", user_id), thread_id=thread_id)
        async with self._sf() as session:
            row = await session.get(ThreadMetaRow, thread_id)
            if row is None:
                return not require_existing
            return conversations_access.owns(row.user_id, user_id)

    async def search(
        self,
        *,
        metadata: dict[str, Any] | None = None,
        query: str | None = None,
        status: str | None = None,
        archived: bool | None = None,
        project_id: str | None | _ProjectFilterUnset = PROJECT_FILTER_UNSET,
        limit: int = 100,
        offset: int = 0,
        user_id: str | None | _AutoSentinel = AUTO,
        include_synths: bool = True,
    ) -> list[dict[str, Any]]:
        """Search threads with optional metadata and status filters.

        Owner filter is enforced by default: caller must be in a user
        context. Pass ``user_id=None`` to bypass (migration/CLI).
        """
        resolved_user_id = resolve_user_id(user_id, method_name="ThreadMetaRepository.search")
        marks = self.own_marks(resolved_user_id) if include_synths else None
        pinned_order = self._flag(marks, THREAD_PINNED_METADATA_KEY, marks and marks.pinned)
        if marks is None:
            stmt = select(ThreadMetaRow)
        else:
            stmt = select(ThreadMetaRow, marks.bound.label("bound"), marks.pinned, marks.archived).outerjoin(marks.table, marks.on)
        stmt = stmt.order_by(
            pinned_order.desc(),
            ThreadMetaRow.updated_at.desc(),
            ThreadMetaRow.thread_id.desc(),
        )

        def answer(found):
            return self.with_own_marks(self._row_to_dict(found[0]), *found[1:]) if marks is not None else self._row_to_dict(found[0])

        needle = query.strip().casefold() if query else ""
        if resolved_user_id is not None:
            # An assignment's conversation is found by its title, and is on no list.
            stmt = stmt.where(await self._scope(resolved_user_id, assignments=bool(needle), include_synths=include_synths))
        if status:
            stmt = stmt.where(ThreadMetaRow.status == status)

        if metadata:
            applied = 0
            for key, value in metadata.items():
                try:
                    stmt = stmt.where(json_match(ThreadMetaRow.metadata_json, key, value))
                    applied += 1
                except (ValueError, TypeError) as exc:
                    logger.warning("Skipping metadata filter key %s: %s", ascii(key), exc)
            if applied == 0:
                # Comma-separated plain string (no list repr / nested
                # quoting) so the 400 detail surfaced by the Gateway is
                # easy for clients to read. Sorted for determinism.
                rejected_keys = ", ".join(sorted(str(k) for k in metadata))
                raise InvalidMetadataFilterError(f"All metadata filter keys were rejected as unsafe: {rejected_keys}")

        if archived is not None:
            # CASE handles missing/JSON-null keys and non-boolean legacy values
            # identically on SQLite and Postgres, including for the active view.
            archive_flag = self._flag(marks, THREAD_ARCHIVED_METADATA_KEY, marks and marks.archived)
            stmt = stmt.where(archive_flag == int(archived))
        if not isinstance(project_id, _ProjectFilterUnset):
            if project_id is None:
                stmt = stmt.where(ThreadMetaRow.project_id.is_(None))
            else:
                stmt = stmt.where(ThreadMetaRow.project_id == project_id)

        async with self._sf() as session:
            if not needle:
                result = await session.execute(stmt.limit(limit).offset(offset))
                return [answer(r) for r in result.all()]
            # Casefold is dialect-independent (including ß -> ss). Scan bounded
            # metadata batches and stop as soon as the requested page is full.
            matches = []
            scanned, skipped = 0, 0
            while len(matches) < limit:
                result = await session.execute(stmt.limit(200).offset(scanned))
                batch = list(result.all())
                for row in batch:
                    if needle not in (row[0].display_name or "").casefold():
                        continue
                    if skipped < offset:
                        skipped += 1
                    else:
                        matches.append(answer(row))
                        if len(matches) == limit:
                            break
                if len(batch) < 200:
                    break
                scanned += len(batch)
            return matches

    async def _check_ownership(self, session: AsyncSession, thread_id: str, resolved_user_id: str | None, *, mutation=False) -> bool:
        """Return True if the row exists and is owned (or filter bypassed)."""
        if resolved_user_id is None:
            return True  # explicit bypass
        if mutation and self.instance_authority is not None:
            allowed = await self.instance_authority.mutation_allowed(session, thread_id, resolved_user_id)
            if allowed is not None:
                return allowed
        return await session.scalar(select(ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id == thread_id, await self._scope(resolved_user_id))) is not None

    async def update_terminal_title(self, target: TerminalRoot, title: str) -> None:
        """Recheck the original run's scope and identity under the metadata write lock."""
        async with self._sf() as session:
            sqlite = session.get_bind().dialect.name == "sqlite"
            if sqlite:
                await session.execute(text("BEGIN IMMEDIATE"))
            row = await session.get(ThreadMetaRow, target.thread_id, with_for_update=True)
            if row is None:
                return
            query = terminal_roots(sqlite=sqlite) + " AND t.thread_id = :thread_id"
            current = (await session.execute(text(query), {"owner": DEFAULT_USER_ID, "thread_id": target.thread_id})).one_or_none()
            if current is None or not target.same_conversation(TerminalRoot(*current)):
                return
            row.display_name = title
            row.updated_at = datetime.now(UTC)
            await session.commit()

    async def update_display_name(
        self,
        thread_id: str,
        display_name: str,
        *,
        remove_metadata_keys: tuple[str, ...] = (),
        user_id: str | None | _AutoSentinel = AUTO,
    ) -> None:
        """Update the display name and remove caller-selected stale metadata atomically."""
        resolved_user_id = resolve_user_id(user_id, method_name="ThreadMetaRepository.update_display_name")
        async with self._sf() as session:
            if session.get_bind().dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
                row = await session.get(ThreadMetaRow, thread_id)
            else:
                result = await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread_id).with_for_update())
                row = result.scalar_one_or_none()
            if row is None or not await self._check_ownership(session, thread_id, resolved_user_id, mutation=True):
                return
            row.display_name = display_name
            metadata = dict(row.metadata_json or {})
            for key in remove_metadata_keys:
                metadata.pop(key, None)
            row.metadata_json = metadata
            row.updated_at = datetime.now(UTC)
            await session.commit()

    async def update_status(
        self,
        thread_id: str,
        status: str,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
    ) -> None:
        resolved_user_id = resolve_user_id(user_id, method_name="ThreadMetaRepository.update_status")
        async with self._sf() as session:
            if session.get_bind().dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
                row = await session.get(ThreadMetaRow, thread_id)
            else:
                row = (await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread_id).with_for_update())).scalar_one_or_none()
            if row is None:
                return
            if not await self._check_ownership(session, thread_id, resolved_user_id, mutation=True):
                return
            await session.execute(update(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread_id, conversations_access.owned_by(ThreadMetaRow, row.user_id)).values(status=status, updated_at=datetime.now(UTC)))
            await session.commit()

    async def update_metadata(
        self,
        thread_id: str,
        metadata: dict,
        *,
        touch: bool = True,
        display_name: str | None = None,
        remove_metadata_keys: tuple[str, ...] = (),
        user_id: str | None | _AutoSentinel = AUTO,
    ) -> None:
        """Merge ``metadata`` into ``metadata_json``.

        The row is locked before the read-modify-write merge so concurrent
        callers cannot replace each other's keys. SQLite acquires its write
        transaction before reading; databases with row-level locking use
        ``SELECT ... FOR UPDATE``. No-op if the row does not exist or the
        user_id check fails.

        ``touch`` refreshes ``updated_at`` (default); pass ``touch=False`` to
        preserve recency ordering for metadata-only changes such as pin/unpin.
        """
        resolved_user_id = resolve_user_id(user_id, method_name="ThreadMetaRepository.update_metadata")
        async with self._sf() as session:
            if session.get_bind().dialect.name == "sqlite":
                # A deferred SQLite transaction does not reserve the writer
                # until the UPDATE, which is too late for a read-modify-write
                # merge. BEGIN IMMEDIATE serializes writers before the read,
                # including writers in other processes using the same file.
                await session.execute(text("BEGIN IMMEDIATE"))
                row = await session.get(ThreadMetaRow, thread_id)
            else:
                result = await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread_id).with_for_update())
                row = result.scalar_one_or_none()
            if row is None:
                return
            if not await self._check_ownership(session, thread_id, resolved_user_id, mutation=True):
                return
            if await self._own(session, thread_id, resolved_user_id) is not None:
                # On a synth's thread the two keys are the caller's own, never the thread's.
                metadata = dict(metadata)
                own = {key: metadata.pop(key) for key in (THREAD_PINNED_METADATA_KEY, THREAD_ARCHIVED_METADATA_KEY) if key in metadata}
                if own:
                    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow

                    mine = await session.get(AgentConversationParticipantRow, (thread_id, resolved_user_id), with_for_update=True, populate_existing=True)
                    if mine is None or mine.left_at is not None:
                        return
                    if THREAD_PINNED_METADATA_KEY in own:
                        mine.pinned = own[THREAD_PINNED_METADATA_KEY] is True
                    if THREAD_ARCHIVED_METADATA_KEY in own:
                        mine.archived = own[THREAD_ARCHIVED_METADATA_KEY] is True
                if not metadata and display_name is None and not remove_metadata_keys:
                    await session.commit()
                    return
            merged = dict(row.metadata_json or {})
            merged.update(metadata)
            for key in remove_metadata_keys:
                merged.pop(key, None)
            if display_name is not None:
                row.display_name = display_name
            row.metadata_json = merged
            if touch:
                row.updated_at = datetime.now(UTC)
            else:
                # ``updated_at`` has an ``onupdate`` hook that fires on any row
                # UPDATE unless the column has an explicit SET value. Mark the
                # current value dirty so SQLAlchemy emits it in SET, skips the
                # hook, and preserves recency ordering.
                flag_modified(row, "updated_at")
            await session.commit()

    async def update_owner(
        self,
        thread_id: str,
        owner_user_id: str,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
    ) -> None:
        """Move a thread metadata row to ``owner_user_id``."""
        if self.instance_authority is not None and await self.instance_authority.binding(thread_id) is not None:
            return
        resolved_user_id = resolve_user_id(user_id, method_name="ThreadMetaRepository.update_owner")
        async with self._sf() as session:
            if session.get_bind().dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
                row = await session.get(ThreadMetaRow, thread_id)
            else:
                row = (await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread_id).with_for_update())).scalar_one_or_none()
            if row is None or not await self._check_ownership(session, thread_id, resolved_user_id, mutation=True):
                return
            row.user_id = owner_user_id
            row.updated_at = datetime.now(UTC)
            await session.commit()

    async def delete(
        self,
        thread_id: str,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
        admission=None,
    ) -> None:
        """Remove the row; ``admission`` may still refuse, under the locks of the deletion."""
        resolved_user_id = resolve_user_id(user_id, method_name="ThreadMetaRepository.delete")
        async with self._sf() as session:
            if session.get_bind().dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
                row = await session.get(ThreadMetaRow, thread_id)
            else:
                row = (await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread_id).with_for_update())).scalar_one_or_none()
            if row is None or not await self._check_ownership(session, thread_id, resolved_user_id, mutation=True):
                return
            if admission is not None:
                await admission(session)
            await session.delete(row)
            await session.commit()
