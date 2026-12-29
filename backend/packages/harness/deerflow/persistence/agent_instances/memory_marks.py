"""A synth's place in each conversation it has learned from.

The mark is what DeerMem's extraction watermark keeps, so that a conversation is
not learned from twice. It is written in the transaction that holds the
conversation's row, so that none is written for a deleted one. It goes with its
conversation or its synth; clearing a memory leaves it.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from deerflow.persistence.agent_instances.model import AgentMemoryMarkRow
from deerflow.persistence.memory_items import PersonMemoryMarkRow


async def read_mark(session: AsyncSession, instance_id: str, thread_id: str) -> list[str] | None:
    row = AgentMemoryMarkRow
    return await session.scalar(select(row.mark).where(row.instance_id == instance_id, row.thread_id == thread_id))


async def keep_mark(session: AsyncSession, instance_id: str, thread_id: str, mark: list[str], handed_at: datetime) -> None:
    """Keep *mark* unless the one kept is of this hand-over or of a later one."""
    insert = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(AgentMemoryMarkRow).values(instance_id=instance_id, thread_id=thread_id, mark=mark, handed_at=handed_at)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=["instance_id", "thread_id"],
            set_={"mark": statement.excluded.mark, "handed_at": statement.excluded.handed_at},
            where=AgentMemoryMarkRow.handed_at < statement.excluded.handed_at,
        )
    )


async def drop_oldest_marks(session: AsyncSession, instance_id: str, keep: int) -> None:
    """Leave a synth the *keep* marks of the latest hand-overs."""
    row = AgentMemoryMarkRow
    oldest = select(row.thread_id).where(row.instance_id == instance_id).order_by(row.handed_at.desc()).offset(keep)
    await session.execute(delete(row).where(row.instance_id == instance_id, row.thread_id.in_(oldest)))


async def forget_marks_of_thread(session: AsyncSession, thread_id: str) -> None:
    """The conversation is gone: no memory keeps a place in it, a synth's or a person's."""
    for row in (AgentMemoryMarkRow, PersonMemoryMarkRow):
        await session.execute(delete(row).where(row.thread_id == thread_id))
