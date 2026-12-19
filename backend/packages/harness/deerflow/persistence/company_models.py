"""Company model keys. The audit trail outlives the key, but contains no key material."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base


class CompanyModelKey(Base):
    __tablename__ = "company_model_keys"
    sequence: Mapped[int] = mapped_column(primary_key=True)
    id: Mapped[str] = mapped_column(sa.String(36), unique=True)
    provider: Mapped[str | None] = mapped_column(sa.String(100))
    address: Mapped[str] = mapped_column(sa.Text)
    ciphertext: Mapped[str] = mapped_column(sa.Text)
    last_four: Mapped[str | None] = mapped_column(sa.String(4))
    added_by_id: Mapped[str] = mapped_column(sa.String(64))
    added_by: Mapped[str] = mapped_column(sa.String(320))
    added_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    models: Mapped[list[dict]] = mapped_column(sa.JSON)
    first: Mapped[bool]
    version: Mapped[int]

    def __repr__(self):
        return f"CompanyModelKey(id={self.id!r})"


class CompanyModelEvent(Base):
    __tablename__ = "company_model_events"
    sequence: Mapped[int] = mapped_column(primary_key=True)
    key_id: Mapped[str] = mapped_column(sa.String(36))
    action: Mapped[str] = mapped_column(sa.String(24))
    actor_id: Mapped[str] = mapped_column(sa.String(64))
    actor: Mapped[str] = mapped_column(sa.String(320))
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))


class CompanyModelCheck(Base):
    __tablename__ = "company_model_checks"
    sequence: Mapped[int] = mapped_column(primary_key=True)
    started: Mapped[float]
