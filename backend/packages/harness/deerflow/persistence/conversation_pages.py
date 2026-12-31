"""Short-lived SQL orders. Only references, never titles or message bodies."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base
from deerflow.persistence.clock import UtcDateTime


class Walk(Base):
    __tablename__ = "conversation_walks"
    id: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(sa.String(128), index=True)
    scope: Mapped[str] = mapped_column(sa.String(64))
    expires: Mapped[datetime] = mapped_column(UtcDateTime(), index=True)
    secret: Mapped[bytes] = mapped_column(sa.LargeBinary(44))


class Place(Base):
    __tablename__ = "conversation_places"
    walk: Mapped[str] = mapped_column(sa.ForeignKey("conversation_walks.id", ondelete="CASCADE"), primary_key=True)
    n: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    thread_id: Mapped[str] = mapped_column(sa.ForeignKey("threads_meta.thread_id", ondelete="CASCADE"), index=True)
    incarnation: Mapped[str | None] = mapped_column(sa.String(32))
    participation: Mapped[str | None] = mapped_column(sa.String(32))
