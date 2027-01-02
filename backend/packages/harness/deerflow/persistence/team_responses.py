"""Shared records have no dependence on a person's continued membership or account."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base
from deerflow.persistence.clock import UtcDateTime


class TeamResponseRow(Base):
    """At most one response. The question owns the response time and its destination."""

    __tablename__ = "team_responses"
    question_id: Mapped[str] = mapped_column(sa.ForeignKey("team_questions.id"), primary_key=True)
    responder: Mapped[str] = mapped_column(sa.String(36))
    reply: Mapped[str | None] = mapped_column(sa.Text)
    first_task: Mapped[str | None] = mapped_column(sa.String(36))
    __table_args__ = (sa.CheckConstraint("(reply IS NULL) <> (first_task IS NULL)", name="response_kind"),)


class TeamTaskRow(Base):
    """One immutable definition. No registration in the scheduler or grant to its setter."""

    __tablename__ = "team_tasks"
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    team_id: Mapped[str] = mapped_column(sa.ForeignKey("teams.id"))
    question_id: Mapped[str] = mapped_column(sa.ForeignKey("team_questions.id"))
    setter: Mapped[str] = mapped_column(sa.String(36))
    stay: Mapped[int] = mapped_column(sa.BigInteger)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())
    instructions: Mapped[str] = mapped_column(sa.Text)
    run_at: Mapped[datetime] = mapped_column(UtcDateTime())
    zone: Mapped[str] = mapped_column(sa.String(128))
    revision: Mapped[int]
    __table_args__ = (
        sa.CheckConstraint("created_at < run_at AND revision > 0", name="team_task_terms"),
        sa.Index("ix_team_task_links", "team_id", "question_id", "created_at", "id"),
    )


class TeamWorkPermissionRow(Base):
    """Only a controlled host writes evidence for these team-wide operations."""

    __tablename__ = "team_work_permissions"
    user_id: Mapped[str] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    team_id: Mapped[str] = mapped_column(sa.ForeignKey("teams.id"), primary_key=True)
    account_created: Mapped[datetime] = mapped_column(UtcDateTime())
    stay: Mapped[int] = mapped_column(sa.BigInteger)
    version: Mapped[str] = mapped_column(sa.String(32))
    can_create: Mapped[bool] = mapped_column(sa.Boolean(create_constraint=True, name="work_create_flag"))
    can_read: Mapped[bool] = mapped_column(sa.Boolean(create_constraint=True, name="work_read_flag"))
    __table_args__ = (sa.CheckConstraint("length(version) = 32 AND stay > 0", name="work_permission_version"),)


class TeamResponseClaimRow(Base):
    """A pending review becomes a receipt on submission. Task removal cannot erase a receipt."""

    __tablename__ = "team_response_claims"
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    account_created: Mapped[datetime] = mapped_column(UtcDateTime())
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime())
    question_id: Mapped[str] = mapped_column(sa.ForeignKey("team_questions.id"))
    payload: Mapped[str] = mapped_column(sa.String(64))
    authority: Mapped[str] = mapped_column(sa.String(64))
    retry_key: Mapped[str | None] = mapped_column(sa.String(128))
    task_id: Mapped[str | None] = mapped_column(sa.String(36))
    __table_args__ = (
        sa.UniqueConstraint("user_id", "retry_key"),
        sa.Index("ix_response_cleanup", "expires_at", sqlite_where=sa.text("retry_key IS NULL"), postgresql_where=sa.text("retry_key IS NULL")),
    )
