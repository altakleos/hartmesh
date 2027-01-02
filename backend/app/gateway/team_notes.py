"""Private, one-attempt note reviews. No live host or writer."""

import hashlib
import json
from abc import ABC, abstractmethod
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from weakref import WeakKeyDictionary

from sqlalchemy import select

from app.gateway.auth.models import User
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.team_questions import _READERS, _REVIEW_LIFE, Unavailable, _period, _question_actor, _text
from app.gateway.teams import _active
from deerflow.access.team_notes import Collection, Entry, require_editor, require_ordinary, require_reader
from deerflow.access.teams import Denied, require
from deerflow.persistence import memory_items as items
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.clock import db_now
from deerflow.persistence.memory_item_fields import same_text
from deerflow.persistence.team_questions import TeamQuestionPeriodRow
from deerflow.persistence.teams import TeamStayRow


@dataclass(frozen=True, repr=False, eq=False)
class Review:
    team: str
    collection: str
    kind: str
    item: str
    revision: int
    text: str
    action: str
    replacement: str | None
    readers: int
    visible: tuple[str, ...]


@dataclass(frozen=True, repr=False)
class _Snapshot:
    actor: User
    collection: Collection
    entry: Entry | None
    stay: TeamStayRow
    period: TeamQuestionPeriodRow
    held: items.Held
    row: items.MemoryItemRow | None


@dataclass(frozen=True, repr=False)
class _Binding:
    payload: bytes
    authority: bytes
    issued: datetime


def _digest(*evidence):
    return hashlib.sha256(json.dumps(evidence, sort_keys=True, default=datetime.isoformat).encode()).digest()


class TeamNotes(ABC):
    """Use an authenticated User. Only the controlled host resolves resources."""

    def __init__(self, sessions, *, clock=None):
        self.sessions, self.clock = sessions, clock
        # Bind by object identity as well as content. Abandoned drafts leave no record.
        self._pending: WeakKeyDictionary[Review, _Binding] = WeakKeyDictionary()

    @abstractmethod
    async def _evidence(self, session, key, item) -> tuple[Collection, Entry | None]:
        """Read current evidence under the account lock. Never reuse identities or versions."""

    @asynccontextmanager
    async def _transaction(self):
        try:
            async with self.sessions.begin() as session:
                await SQLiteUserRepository.serialize_accounts(session)
                yield session
        except Denied:
            raise
        except Exception:
            # Driver errors can contain private text or account identities.
            raise Unavailable("Note status unavailable") from None

    async def _now(self, session):
        if self.clock is not None:
            return self.clock()
        return datetime.fromtimestamp(await session.scalar(select(db_now(session.get_bind().dialect.name))), UTC)

    async def _read(self, session, actor, key, item) -> _Snapshot:
        require(type(actor) is User and type(actor.token_version) is int)
        actor = actor.model_copy()
        await _question_actor(session, actor)
        person = str(actor.id)
        collection, entry = await self._evidence(session, _text(key, 32), _text(item, items.MAX_ID_CHARS))
        require(type(collection) is Collection and type(collection.readers) is tuple and len(collection.readers) <= _READERS)
        stay = await require_reader(session, collection, key, person, actor.created_at)
        period = await _period(session, collection.team, await self._now(session))
        people = await session.run_sync(items.hold_accounts, [person])
        require(person in people)
        instance = await session.get(AgentInstanceRow, collection.instance, with_for_update=True)
        require(instance is not None and instance.status == "active" and instance.generation == collection.generation and instance.sharing == "shared")
        held = await session.run_sync(items.lock, items.of_bot(instance.id))
        row = await session.scalar(select(items.MemoryItemRow).where(items.where(held.memory), items.MemoryItemRow.id == item))
        if row is None:
            require(entry is None)
        else:
            require_ordinary(entry, collection, item, row)
        return _Snapshot(actor, collection, entry, stay, period, held._replace(people=people), row)

    async def recover(self, actor: User, collection: str, item: str) -> str | None:
        """Only the currently readable text. Absence says nothing about the outcome."""
        async with self._transaction() as session:
            row = (await self._read(session, actor, collection, item)).row
            return row.text if row is not None else None

    async def _proposal(self, session, note: _Snapshot, action, replacement):
        collection, row, stay = note.collection, note.row, note.stay
        require(row is not None and note.entry is not None and note.period.ended_at is None)
        active, policy = await _active(session)
        require_editor(stay, policy, action)
        if action == "change_note":
            require(type(replacement) is str)
            replacement = _text(replacement.strip(), items.MAX_TEXT_BYTES)
            require(replacement != row.text)
            twin = select(items.MemoryItemRow.n).where(items.where(note.held.memory), items.MemoryItemRow.n != row.n, items.MemoryItemRow.same == same_text(replacement))
            require(await session.scalar(twin.limit(1)) is None)
        else:
            require(replacement is None)
        visible = tuple(reader.person for reader in collection.readers if reader.visible)
        review = Review(collection.team, collection.id, collection.kind, row.id, row.revision, row.text, action, replacement, len(collection.readers), visible)
        authority = _digest(
            stay.user_id,
            note.actor.created_at,
            note.actor.token_version,
            stay.n,
            stay.role,
            note.period.id,
            active.revision,
            policy.digest,
            asdict(collection),
            asdict(note.entry),
            note.held.row.epoch,
            note.held.row.revision,
        )
        return review, authority

    async def review(self, actor: User, collection: str, item: str, action: str, replacement: str | None = None) -> Review:
        async with self._transaction() as session:
            note = await self._read(session, actor, collection, item)
            review, authority = await self._proposal(session, note, action, replacement)
            binding = _Binding(_digest(asdict(review)), authority, await self._now(session))
        self._pending[review] = binding
        return review

    @asynccontextmanager
    async def _checked(self, actor: User, review: Review):
        """Consume the original review. The host's one operation must finish inside this transaction."""
        require(type(review) is Review)
        pending = self._pending.pop(review, None)
        require(pending is not None)
        async with self._transaction() as session:
            require(_digest(asdict(review)) == pending.payload)
            note = await self._read(session, actor, review.collection, review.item)
            current, authority = await self._proposal(session, note, review.action, review.replacement)
            require(authority == pending.authority and _digest(asdict(current)) == pending.payload)
            require(pending.issued <= await self._now(session) < pending.issued + _REVIEW_LIFE)
            yield session, note.held, current, note.stay.user_id
