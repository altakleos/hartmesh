"""What works again for somebody who was turned on again, until they have read it.

``account_returned_work`` keeps what came back; whether it still works is asked at
each read, by what makes it work: so nothing is told that the person or somebody
else has stopped since.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.gateway.auth import account_acts, account_holds, account_work
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.service_connections.model import ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.user.access import AccountReturnedWorkRow


async def read(session: AsyncSession, account_id: str) -> dict[str, Any] | None:
    """What the person has not read yet, or None. For almost everybody this is one query that finds nothing."""
    row = AccountReturnedWorkRow
    unread = {found.act_id: found for found in await session.scalars(select(row).where(row.account_id == account_id, row.told_at.is_(None)))}
    if not unread:
        return None
    act = await account_acts.last(session, account_id, account_acts.TURNED_ON)
    found = unread.get(act.id) if act is not None else None
    if found is None or await account_work.still_bringing_back(session, account_id):
        return None
    schedule, app = ScheduledTaskRow, ChannelConnectionRow
    connection, grant, synth = ServiceConnectionRow, SynthConnectionGrantRow, AgentInstanceRow
    schedules = select(func.count()).where(schedule.id.in_(account_holds.returned_ids(found, account_holds.SCHEDULES)), schedule.user_id == account_id, schedule.status == "enabled")
    apps = select(app.provider).distinct().where(app.id.in_(account_holds.returned_ids(found, account_holds.CHAT_APPS)), app.owner_user_id == account_id, app.status == "connected").order_by(app.provider)
    connections = (
        select(func.count(connection.id.distinct()))
        .join(grant, grant.connection_id == connection.id)
        .join(synth, synth.id == grant.agent_instance_id)
        .where(
            connection.id.in_(account_holds.returned_ids(found, account_holds.CONNECTIONS)),
            connection.owner_user_id == account_id,
            connection.state == "connected",
            grant.user_id == account_id,
            synth.status == "active",
        )
    )
    works = {"schedules": await session.scalar(schedules), "apps": list(await session.scalars(apps)), "connections": await session.scalar(connections)}
    return {"id": found.act_id, **works} if any(works.values()) else None


async def told(session: AsyncSession, account_id: str, act_id: str) -> None:
    """The person has read this; anything else that is waiting still waits."""
    row = AccountReturnedWorkRow
    await session.execute(update(row).where(row.account_id == account_id, row.act_id == act_id, row.told_at.is_(None)).values(told_at=datetime.now(UTC)))
