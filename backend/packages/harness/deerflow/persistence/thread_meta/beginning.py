"""When a conversation began, counting what it holds that was written before it was made.

A branch and a side chat hold what their source held, a conversation in which an
earlier one was read holds that one's text, and a launch holds its task's prompt.
``threads_meta.began_at`` says so where it is before the moment the row was made,
and ``began_as`` how the conversation was started. Only the host writes the two;
no client sets or reads them.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deerflow.persistence.shared_publications.model import SharedPublicationRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow

# What is said of a conversation whose beginning can't be told: it counts as old.
OLD = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Beginning:
    """What a new conversation is started as: ``branch``, ``side_chat``, ``launch`` or nothing.

    It begins at ``at``, or else where ``source`` began. One continued from a
    shared copy begins where the conversation began that ``publication`` was taken
    from. A source that can't be found makes the new conversation old.
    """

    kind: str | None
    source: str | None = None
    at: datetime | str | None = None
    publication: str | None = None


# For a row made for a conversation that existed before it: how old it is can't be told.
EARLIER = Beginning(None, at=OLD)


def shared_source(publication_id: str):
    """The conversation a shared copy was taken from, as a query: empty once the copy is removed.

    The copy being shared is what lets another person take it over, so nothing
    is asked about the conversation itself.
    """
    found = select(SharedPublicationRow.from_thread_id).where(SharedPublicationRow.publication_id == publication_id, SharedPublicationRow.removed_at.is_(None))
    return found.scalar_subquery()


def beginning_of(began_at: datetime | None, created_at: datetime) -> datetime:
    """The two columns as one aware moment; SQLite gives them back without their zone."""
    moment = began_at or created_at
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


async def conversation_began(session: AsyncSession, thread_id: str, *only) -> datetime:
    """When this conversation began. ``only`` adds conditions; a row they leave out counts as absent."""
    found = (await session.execute(select(ThreadMetaRow.began_at, ThreadMetaRow.created_at).where(ThreadMetaRow.thread_id == thread_id, *only))).one_or_none()
    return OLD if found is None else beginning_of(*found)


async def conversations_began(session: AsyncSession, thread_ids: Collection[str]) -> dict[str, datetime]:
    """``conversation_began`` for several in one query; one without a row is left out."""
    found = await session.execute(select(ThreadMetaRow.began_at, ThreadMetaRow.created_at, ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id.in_(thread_ids)))
    return {thread_id: beginning_of(began_at, created_at) for began_at, created_at, thread_id in found}
