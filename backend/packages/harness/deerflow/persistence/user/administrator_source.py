"""ORM model for where the administrator role of an account comes from."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base

#: The company's sign-in says so; an administrator or the operator decided so here; so since the installation was set up.
PROVIDER, HERE, START = "provider", "here", "start"


class AdministratorSourceRow(Base):
    """One reason why an account is an administrator; it is one as long as there is any.

    Written only by ``app.gateway.auth.account_rules``, together with
    ``users.system_role``. ``by_kind`` and ``by_id`` name who decided, as in
    ``account_acts``, and are empty for the other sources. ``at`` is empty for
    whoever was an administrator before this was recorded.
    """

    __tablename__ = "administrator_sources"

    account_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source: Mapped[str] = mapped_column(String(16), primary_key=True)
    by_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    by_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
