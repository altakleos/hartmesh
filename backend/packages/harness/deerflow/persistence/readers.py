"""Cancellation-safe cleanup for repository-owned read sessions."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.utils.file_io import await_drained


@asynccontextmanager
async def reader_session(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    session = sessions()
    try:
        yield session
    finally:
        # AsyncSession.__aexit__ shields close in a detached task. A cancelled
        # reader must instead retain its own rollback/connection return until
        # shutdown can safely let the engine owner dispose persistence.
        await await_drained(session.close())


@asynccontextmanager
async def lent_or_own(session: AsyncSession | None, sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """The session that the caller lends, which stays open, or a reader of our own.

    A query on a lent session names ``populate_existing``: the caller may hold the row from an earlier query.
    """
    if session is not None:
        yield session
        return
    async with reader_session(sessions) as own:
        yield own


@asynccontextmanager
async def one_moment(sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """A session whose queries all see the database as it was at the first of them. For reading only.

    PostgreSQL otherwise shows each query what was committed until then, and
    SQLite's driver begins no transaction for a query.
    """
    async with reader_session(sessions) as session:
        if session.get_bind().dialect.name == "sqlite":
            await (await session.connection()).exec_driver_sql("BEGIN")
        else:
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        yield session
