"""One row of a person's new chat: the days it stood there, and when it was used."""

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base


class FirstPageRow(Base):
    __tablename__ = "first_page_rows"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    # ``pack:<id>``, ``synth:<id>``, ``company``, ``company:away`` or ``before``.
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    # The person's local dates on which a visible page reported it.
    days: Mapped[list[str]] = mapped_column(JSON, default=list)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # On ``before`` only: when the rows of then were marked used for this person.
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
