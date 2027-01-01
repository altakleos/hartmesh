"""Stored team memberships for one account, including completed stays."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deerflow.persistence.teams import TeamStayRow
from deerflow.persistence.user.model import UserRow


async def stays(session: AsyncSession, user_id: str) -> list[TeamStayRow]:
    """Seat release hides history before the account cleanup worker removes it."""
    query = select(TeamStayRow).join(UserRow).where(TeamStayRow.user_id == user_id, UserRow.released_at.is_(None)).order_by(TeamStayRow.n)
    return list(await session.scalars(query))
