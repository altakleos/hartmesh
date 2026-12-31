import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from deerflow.persistence import models
from deerflow.persistence.base import Base


@pytest.mark.asyncio
async def test_empty_install_gets_one_policy_and_no_teams(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/team.db")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            assert (await conn.execute(sa.select(models.TeamRow))).all() == []
            assert (await conn.execute(sa.select(models.TeamStayRow))).all() == []
            rule = models.TeamPolicyRow
            assert (await conn.execute(sa.select(rule.version, rule.revision))).all() == [(1, 1)]
            await conn.execute(sa.delete(rule))
            await conn.run_sync(Base.metadata.create_all)
            assert not (await conn.execute(sa.select(rule))).all()
    finally:
        await engine.dispose()
