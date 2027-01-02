"""A team's hierarchy and membership intervals are independent of resource grants."""

import asyncio
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.util.concurrency import await_only, in_greenlet

from deerflow.persistence.base import Base
from deerflow.persistence.clock import UtcDateTime


class TeamRow(Base):
    __tablename__ = "teams"
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    name: Mapped[str] = mapped_column(sa.Text)
    parent_id: Mapped[str | None] = mapped_column(sa.ForeignKey("teams.id"))
    __table_args__ = (sa.CheckConstraint("id <> parent_id", name="team_not_parent"),)


class TeamStayRow(Base):
    __tablename__ = "team_stays"
    n: Mapped[int] = mapped_column(sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True)
    team_id: Mapped[str] = mapped_column(sa.ForeignKey("teams.id"))
    user_id: Mapped[str] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(sa.String(16))
    joined_at: Mapped[datetime] = mapped_column(UtcDateTime())
    left_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    __table_args__ = (
        sa.CheckConstraint("role IN ('member','manager')", name="team_stay_role"),
        sa.Index("uq_team_current", "team_id", "user_id", unique=True, sqlite_where=sa.text("left_at IS NULL"), postgresql_where=sa.text("left_at IS NULL")),
    )


class TeamPolicyRow(Base):
    __tablename__ = "team_policy"
    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=False)
    version: Mapped[int]
    revision: Mapped[int] = mapped_column(sa.BigInteger)
    rules: Mapped[str] = mapped_column(sa.Text)
    digest: Mapped[str] = mapped_column(sa.String(64))
    __table_args__ = (sa.CheckConstraint("id = 1", name="single_team_policy"),)


def installation_policy(*, legacy=True, version=None):
    """Preserve the original seed selectors used by migrations 0107 and 0114."""
    from deerflow.access.team_policy import default_policy

    if version is None:
        version = 1 if legacy else 2
    if in_greenlet():
        return await_only(asyncio.to_thread(default_policy, version=version))
    return default_policy(version=version)


@sa.event.listens_for(TeamPolicyRow.__table__, "after_create")
def initial_policy(table, connection, **kw):
    policy = installation_policy(version=3)
    connection.execute(table.insert().values(id=1, version=policy.version, revision=1, rules=policy.text, digest=policy.digest))
