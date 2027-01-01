"""Schema creation must not read the installation rules on the event loop."""

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from deerflow.persistence.models import TeamPolicyRow


@pytest.mark.asyncio
async def test_create_initial_policy_off_loop():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(TeamPolicyRow.__table__.create)
            assert (await connection.execute(sa.select(TeamPolicyRow.revision))).scalar_one() == 1
    finally:
        await engine.dispose()
