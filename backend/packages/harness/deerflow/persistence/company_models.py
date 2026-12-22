"""Company model keys. The audit trail outlives the key, but contains no key material."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base


class CompanyKey(Base):
    __tablename__ = "company_model_keys"
    purpose: Mapped[str] = mapped_column(sa.String(10), server_default="model")
    __mapper_args__ = {"polymorphic_on": purpose, "polymorphic_abstract": True}
    sequence: Mapped[int] = mapped_column(primary_key=True)
    id: Mapped[str] = mapped_column(sa.String(36), unique=True)
    provider: Mapped[str | None] = mapped_column(sa.String(100))
    address: Mapped[str] = mapped_column(sa.Text)
    ciphertext: Mapped[str] = mapped_column(sa.Text)
    last_four: Mapped[str | None] = mapped_column(sa.String(4))
    added_by_id: Mapped[str] = mapped_column(sa.String(64))
    added_by: Mapped[str] = mapped_column(sa.String(320))
    added_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    # Each ``{"id": ...}``; a model a previous release saved also carries
    # ``name`` and ``entry`` (what it was called with, without the key), and
    # may carry ``place`` and ``off`` (switched off: never offered).
    models: Mapped[list[dict]] = mapped_column(sa.JSON)
    reached: Mapped[list[str] | None] = mapped_column(sa.JSON(none_as_null=True))
    reached_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    first: Mapped[bool]
    version: Mapped[int]
    # A moved key whose saved value could not be decrypted: kept, never used.
    unreadable: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    # The setting of the earlier "Provider keys" this key stands for.
    setting: Mapped[str | None] = mapped_column(sa.String(64))
    # The key's own ``first``, kept while a setting that joined it holds it:
    # the setting leaving puts it back.
    own_first: Mapped[bool | None] = mapped_column(sa.Boolean)

    def __repr__(self):
        return f"{type(self).__name__}(id={self.id!r})"


class CompanyModelKey(CompanyKey):
    __mapper_args__ = {"polymorphic_identity": "model"}


class CompanySearchKey(CompanyKey):
    __mapper_args__ = {"polymorphic_identity": "search"}


class SearchChange(Base):
    """Each change records the resulting explicit selection, if any."""

    __tablename__ = "web_search_changes"
    sequence: Mapped[int] = mapped_column(primary_key=True)
    action: Mapped[str] = mapped_column(sa.String(24))
    key_id: Mapped[str | None] = mapped_column(sa.String(36))
    actor_id: Mapped[str] = mapped_column(sa.String(64))
    actor: Mapped[str] = mapped_column(sa.String(320))
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    provider: Mapped[str | None] = mapped_column(sa.String(100))
    source: Mapped[str | None] = mapped_column(sa.String(16))


class SearchHealth(Base):
    """Only failures confirmed by an independent search are retained."""

    __tablename__ = "web_search_health"
    source: Mapped[str] = mapped_column(sa.String(128), primary_key=True)
    generation: Mapped[str] = mapped_column(sa.String(128))
    kind: Mapped[str] = mapped_column(sa.String(24))
    since: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    checked: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    wait: Mapped[int]


class CompanyMovedModel(Base):
    """A saved model the move wrote, by name and revision: a later start only takes it out of the file."""

    __tablename__ = "company_moved_models"
    sequence: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(100))
    revision: Mapped[str | None] = mapped_column(sa.String(64))


class CompanyModelEvent(Base):
    __tablename__ = "company_model_events"
    sequence: Mapped[int] = mapped_column(primary_key=True)
    key_id: Mapped[str] = mapped_column(sa.String(36))
    action: Mapped[str] = mapped_column(sa.String(24))
    actor_id: Mapped[str] = mapped_column(sa.String(64))
    actor: Mapped[str] = mapped_column(sa.String(320))
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    setting: Mapped[str | None] = mapped_column(sa.String(64))


class CompanyModelCheck(Base):
    __tablename__ = "company_model_checks"
    sequence: Mapped[int] = mapped_column(primary_key=True)
    started: Mapped[float]
