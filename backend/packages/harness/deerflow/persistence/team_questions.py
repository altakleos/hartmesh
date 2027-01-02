"""One message per submission. Only the private claim links it to an account."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base
from deerflow.persistence.clock import UtcDateTime


class TeamQuestionPeriodRow(Base):
    """Controlled evidence only. The current period may already have ended."""

    __tablename__ = "team_question_periods"
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    team_id: Mapped[str] = mapped_column(sa.ForeignKey("teams.id"))
    started_at: Mapped[datetime] = mapped_column(UtcDateTime())
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    is_current: Mapped[bool]
    __table_args__ = (
        sa.CheckConstraint("ended_at >= started_at AND (is_current OR ended_at IS NOT NULL)", name="period_order"),
        sa.Index("uq_question_current", "team_id", unique=True, sqlite_where=sa.text("is_current"), postgresql_where=sa.text("is_current")),
    )


class TeamQuestionRow(Base):
    __tablename__ = "team_questions"
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    period_id: Mapped[str] = mapped_column(sa.ForeignKey("team_question_periods.id"))
    words: Mapped[str] = mapped_column(sa.Text)
    sent_at: Mapped[datetime] = mapped_column(UtcDateTime())
    deadline: Mapped[datetime] = mapped_column(UtcDateTime())
    closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    __table_args__ = (sa.CheckConstraint("sent_at < deadline AND (closed_at >= sent_at AND closed_at <= deadline)", name="question_order"),)


class TeamQuestionClaimRow(Base):
    __tablename__ = "team_question_claims"
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    account_created: Mapped[datetime] = mapped_column(UtcDateTime())
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime())
    binding: Mapped[str] = mapped_column(sa.String(64))
    question_id: Mapped[str | None] = mapped_column(sa.ForeignKey("team_questions.id"), unique=True)
    retry_key: Mapped[str | None] = mapped_column(sa.String(128))
    __table_args__ = (
        sa.UniqueConstraint("user_id", "retry_key"),
        sa.CheckConstraint("(question_id IS NULL) = (retry_key IS NULL)", name="claim_state"),
        sa.Index("ix_question_cleanup", "expires_at", sqlite_where=sa.text("question_id IS NULL"), postgresql_where=sa.text("question_id IS NULL")),
    )
