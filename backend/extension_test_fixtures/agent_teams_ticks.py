"""Waiting for a team's jobs while the team service is running."""

import asyncio


async def tick_until(service, team_id, *statuses, owner="alice", timeout=30):
    """Tick until every job of the team has one of these statuses.

    A started service also ticks by itself. While one of its own workers holds
    the team, a manual tick skips that team and returns without waiting, so a
    fixed number of ticks proves nothing. The timeout only bounds hangs.
    """
    seen = "not read"
    try:
        async with asyncio.timeout(timeout):
            while True:
                seen = [job["status"] for job in (await service.db("get", owner, team_id))["jobs"]]
                if all(status in statuses for status in seen):
                    return
                await service.tick()
                await asyncio.sleep(0.01)
    except TimeoutError:
        connected = (owner, team_id) in service.handles
        raise AssertionError(f"Team jobs are {seen} after {timeout} s, expected each to be one of {list(statuses)} (team connected: {connected})") from None
