"""Model and thinking time by chat and person.

A separate table, since thread metadata is visible to all participants and an
update there would re-sort the chat list. An absent row means "never recorded",
an empty one "uses the defaults". The initial values for new chats are in
``user_preferences``. Reference:
``backend/docs/CHAT_MODEL_CHOICE.md``.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime
from itertools import batched
from typing import Any, NamedTuple

from sqlalchemy import DateTime, Index, PrimaryKeyConstraint, String, and_, delete, exists, literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from deerflow.access import conversations as conversations_access
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow
from deerflow.persistence.base import Base
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserPreferenceRow, UserRow

# The thinking times a person can choose. ``pro`` is the usual one: whoever chooses it has no choice of their own.
MODES = ("flash", "thinking", "ultra")
USUAL_MODE = "pro"
MAX_MODEL_NAME = 255
# Where a chat app kept the model chosen there, before there were rows. Its conversations have ``channel_source``.
CHAT_APP_MODEL = "channel_model_name"
_CHAT_APP = "channel_source"
# The mark of a chat that was made from an answer of another one.
BRANCH = "deerflow_branch"
# Fewer than either database allows in one statement.
_AT_ONCE = 500


class Choice(NamedTuple):
    """What differs from the default model and the usual thinking time; None: it doesn't."""

    model_name: str | None = None
    mode: str | None = None


NOTHING = Choice()


class ThreadModelChoiceRow(Base):
    __tablename__ = "thread_model_choices"

    thread_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # A name of the lists. It stays while the model is off or gone.
    model_name: Mapped[str | None] = mapped_column(String(MAX_MODEL_NAME), nullable=True)
    mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("thread_id", "user_id", name="pk_thread_model_choices"),
        Index("ix_thread_model_choices_user_id", "user_id"),
    )


def _insert(session: AsyncSession, table):
    return (pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert)(table)


def _choice(model_name: Any, mode: Any) -> Choice:
    """Read leniently: another release or a program may have written it."""
    name = model_name.strip() if isinstance(model_name, str) else ""
    return Choice(name if 0 < len(name) <= MAX_MODEL_NAME else None, mode if mode in MODES else None)


def _chosen_in_chat_app(metadata: Any) -> Choice | None:
    found = _choice(metadata.get(CHAT_APP_MODEL), None) if isinstance(metadata, Mapping) else NOTHING
    return found if found != NOTHING else None


def _of_chat_app(metadata: Any) -> bool:
    return isinstance(metadata, Mapping) and metadata.get(_CHAT_APP) is not None


class Holding(NamedTuple):
    """*choice* None: nobody said anything. *begins*: the person has not written in the chat yet."""

    choice: Choice | None
    begins: bool


class ThreadModelChoices:
    """The rows and the setting for new chats. Whoever calls has checked that the person may open the chat."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def get(self, thread_id: str, user_id: str) -> Choice | None:
        """The person's choice for the chat; None: they were never asked.

        A model chosen in a chat app before there were rows counts for whoever
        the conversation belongs to, until there is a row.
        """
        async with self._sf() as session:
            row = await session.get(ThreadModelChoiceRow, (thread_id, user_id))
            if row is not None:
                return _choice(row.model_name, row.mode)
            chat = await session.get(ThreadMetaRow, thread_id)
        return _chosen_in_chat_app(chat.metadata_json) if conversations_access.inherits_chat_choice(chat, user_id) else None

    async def holding(self, thread_id: str, user_id: str) -> Holding:
        """What answers the person's next message in the chat, as far as they have a say in it.

        A chat begins for somebody with their first message in it, also when
        others wrote before. Until then what new chats start with holds, except
        in the conversation of a chat app, where it never counts.
        """
        if (choice := await self.get(thread_id, user_id)) is not None:
            return Holding(choice, False)
        async with self._sf() as session:
            chat = await session.get(ThreadMetaRow, thread_id)
            if chat is not None:
                if _of_chat_app(chat.metadata_json):
                    return Holding(None, False)
                # What started for them by itself, such as a scheduled task, is no message of theirs.
                wrote = and_(conversations_access.requested_by(RunRow, user_id), RunRow.operation_kind == "run", RunRow.origin_kind.is_(None))
                # Their own branch goes on with the history of another chat, and no run of it tells.
                if conversations_access.owned_by(chat, user_id) and (chat.metadata_json or {}).get(BRANCH) is True:
                    return Holding(None, False)
                if await session.scalar(select(RunRow.run_id).where(RunRow.thread_id == thread_id, wrote).limit(1)) is not None:
                    return Holding(None, False)
        return Holding(await self.for_new_chats(user_id), True)

    async def settle(self, thread_id: str, user_id: str, choice: Choice) -> None:
        """Keep what a message went with, where nothing is kept. Not in the conversation of a chat app: it has its own ways."""
        async with self._sf() as session:
            chat = await session.get(ThreadMetaRow, thread_id)
        if chat is not None and not _of_chat_app(chat.metadata_json) and _chosen_in_chat_app(chat.metadata_json) is None:
            await self.keep(thread_id, user_id, choice, replace=False)

    async def keep(self, thread_id: str, user_id: str, choice: Choice, *, replace: bool = True) -> bool:
        """Keep *choice*; False where the chat is gone. A deletion that runs beside it leaves no row."""
        chat = (
            select(ThreadMetaRow.thread_id, literal(user_id), literal(choice.model_name, String), literal(choice.mode, String), literal(datetime.now(UTC), DateTime(timezone=True)))
            .where(ThreadMetaRow.thread_id == thread_id)
            .with_for_update(read=True, key_share=True)
        )
        async with self._sf() as session, session.begin():
            statement = _insert(session, ThreadModelChoiceRow).from_select(["thread_id", "user_id", "model_name", "mode", "changed_at"], chat)
            new, keys = statement.excluded, ["thread_id", "user_id"]
            if replace:
                statement = statement.on_conflict_do_update(index_elements=keys, set_={"model_name": new.model_name, "mode": new.mode, "changed_at": new.changed_at})
            else:
                statement = statement.on_conflict_do_nothing(index_elements=keys)
            return (await session.execute(statement)).rowcount > 0

    async def copy(self, source: str, target: str, user_id: str) -> None:
        """What the person chose for *source* holds for *target*, too; nothing where they were never asked."""
        if (choice := await self.get(source, user_id)) is not None:
            await self.keep(target, user_id, choice)

    async def delete_by_thread(self, thread_id: str) -> None:
        async with self._sf() as session, session.begin():
            await session.execute(delete(ThreadModelChoiceRow).where(ThreadModelChoiceRow.thread_id == thread_id))

    async def of(self, user_id: str) -> list[dict[str, Any]]:
        """All of the person's rows, for the download of their data."""
        async with self._sf() as session:
            rows = (await session.execute(select(ThreadModelChoiceRow).where(conversations_access.owned_by(ThreadModelChoiceRow, user_id)).order_by(ThreadModelChoiceRow.thread_id))).scalars()
            return [
                {
                    "thread_id": row.thread_id,
                    "model_name": row.model_name,
                    "mode": row.mode,
                    "changed_at": row.changed_at if row.changed_at.tzinfo else row.changed_at.replace(tzinfo=UTC),
                }
                for row in rows
            ]

    # ── new chats ─────────────────────────────────────────────────────────────

    async def for_new_chats(self, user_id: str) -> Choice | None:
        """What new chats start with; None: the person never said."""
        async with self._sf() as session:
            rows = (await session.execute(select(UserPreferenceRow).where(conversations_access.owned_by(UserPreferenceRow, user_id), UserPreferenceRow.key.in_(Choice._fields)))).scalars()
            found = {row.key: row.value for row in rows}
        return _choice(found.get("model_name"), found.get("mode")) if found else None

    async def keep_for_new_chats(self, user_id: str, choice: Choice) -> bool:
        """Keep *choice* as what new chats start with; False for somebody without an account."""
        async with self._sf() as session, session.begin():
            return await self._write_setting(session, user_id, choice, replace=True)

    @staticmethod
    async def _write_setting(session: AsyncSession, user_id: str, choice: Choice, *, replace: bool) -> bool:
        written = 0
        # In the order of the keys, as everybody writes them, so that two at once wait and never block each other.
        for key, value in sorted(choice._asdict().items()):
            account = select(UserRow.id, literal(key), literal(value, JSON)).where(UserRow.id == user_id)
            statement = _insert(session, UserPreferenceRow).from_select(["user_id", "key", "value"], account)
            keys = ["user_id", "key"]
            statement = statement.on_conflict_do_update(index_elements=keys, set_={"value": statement.excluded.value}) if replace else statement.on_conflict_do_nothing(index_elements=keys)
            written += (await session.execute(statement)).rowcount
        return written > 0

    # ── what a browser kept ───────────────────────────────────────────────────

    async def chats_of(self, user_id: str, named: Iterable[str]) -> tuple[set[str], set[str]]:
        """The person's own chats, and others that they may or may not open.

        Others are: a synth's conversation that they began, wrote in or are in, and of
        *named* every chat that exists and is not their own.
        """
        bound = exists().where(AgentConversationRow.thread_id == ThreadMetaRow.thread_id)
        async with self._sf() as session:
            found = (await session.execute(select(ThreadMetaRow.thread_id, bound).where(conversations_access.owned_by(ThreadMetaRow, user_id)))).all()
            theirs = {thread_id for thread_id, synth in found if not synth}
            others = {thread_id for thread_id, synth in found if synth}
            wrote = select(RunRow.thread_id).where(conversations_access.requested_by(RunRow, user_id), RunRow.operation_kind == "run").distinct()
            others.update((await session.scalars(select(AgentConversationRow.thread_id).where(AgentConversationRow.thread_id.in_(wrote)))).all())
            # Somebody was added there and has not written yet: their first answer is in this browser's word, too.
            people = AgentConversationParticipantRow
            others.update((await session.scalars(select(people.thread_id).where(conversations_access.participant(people, user_id)))).all())
            # A name that no chat can have would stop the database, not only find nothing.
            for names in batched((name for name in dict.fromkeys(named) if name.isprintable()), _AT_ONCE):
                others.update((await session.scalars(select(ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id.in_(names)))).all())
        return theirs, others - theirs

    async def hand_over(self, user_id: str, chats: Collection[str], *, own: Mapping[str, str], general: Choice, new_chats: Choice) -> None:
        """Take over what a browser kept: *own* models of chats, else *general*, for those of *chats* without a choice here.

        *new_chats* is what new chats start with, unless the person has said
        so here. In a conversation of a chat app only the browser's own choice
        for it counts: there the general one never did. Nothing that is here
        changes, so a second browser and a second try are harmless; and it is all
        or nothing, so whoever was not told of success tries again.
        """
        now = datetime.now(UTC)
        async with self._sf() as session, session.begin():
            for names in batched(sorted(chats), _AT_ONCE):
                metadata = ThreadMetaRow.metadata_json
                found = await session.execute(
                    select(ThreadMetaRow.thread_id, metadata[CHAT_APP_MODEL], metadata[_CHAT_APP]).where(ThreadMetaRow.thread_id.in_(names)).order_by(ThreadMetaRow.thread_id).with_for_update(read=True, key_share=True)
                )
                new = []
                for thread_id, model, app in found:
                    if _chosen_in_chat_app({CHAT_APP_MODEL: model}) is not None:
                        continue
                    choice = _choice(own.get(thread_id), None if app is not None else general.mode)
                    if choice.model_name is None and app is None:
                        choice = choice._replace(model_name=general.model_name)
                    if choice != NOTHING:
                        new.append({"thread_id": thread_id, "user_id": user_id, **choice._asdict(), "changed_at": now})
                if new:
                    await session.execute(_insert(session, ThreadModelChoiceRow).on_conflict_do_nothing(index_elements=["thread_id", "user_id"]), new)
            said = select(UserPreferenceRow.key).where(conversations_access.owned_by(UserPreferenceRow, user_id), UserPreferenceRow.key.in_(Choice._fields))
            if new_chats != NOTHING and await session.scalar(said.limit(1)) is None:
                await self._write_setting(session, user_id, new_chats, replace=False)
