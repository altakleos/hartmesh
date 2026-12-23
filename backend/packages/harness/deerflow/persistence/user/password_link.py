"""ORM model for the links with which somebody chooses the password of their account."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Index, String, false, text
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base

_OPEN = text("key_hash IS NOT NULL")


class PasswordLinkRow(Base):
    """One link, written only by ``app.gateway.auth.password_links``.

    The key itself is stored nowhere. ``key_hash`` is emptied when the link is
    used or ended, so a lookup can't tell those from a key that never was, and
    the database holds one open link for an account at most.
    """

    __tablename__ = "password_links"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(36), nullable=False)
    key_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    made_by_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    made_by_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    made_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # The day people are told; the moment it really ends is later than that day everywhere.
    last_day: Mapped[date] = mapped_column(Date, nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # ``users.token_version`` that this link raised: an older session ended because of it.
    session_version: Mapped[int] = mapped_column(nullable=False)
    # Whether the person has yet to hear that this link was used, and when they last did.
    notice_due: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    told_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("uq_password_links_key_hash", "key_hash", unique=True),
        Index("uq_password_links_open", "account_id", unique=True, sqlite_where=_OPEN, postgresql_where=_OPEN),
    )
