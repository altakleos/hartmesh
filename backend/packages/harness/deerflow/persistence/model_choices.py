"""Administrators' choices about the rows people pick from: per-row on/off state, the chosen default, and an event log.

The Gateway writes all three (``app.gateway.provider_keys.model_choices``) and
holds what they say in ``deerflow.config.model_choices``. Each switch and the
default keep the row's name as people knew it then, the model the row was
(its model provider and canonical identifier; both empty for a model known by
its address alone), and whether the lists gave the row (``listed``). A choice
stays with the row of its name; once that name is gone, it follows its model
across the renames the merge makes. Nothing here holds key material.
"""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base

# The actions of the record, and the actors that are no person.
ACTIONS = ("off", "on", "chosen", "kept", "released", "upgraded")
GATEWAY_ACTOR = "gateway-"


class ModelRowSwitch(Base):
    """One row's latest on or off act; no entry for a row nobody has touched."""

    __tablename__ = "model_row_switches"

    name: Mapped[str] = mapped_column(sa.String(255), primary_key=True)
    model_provider: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    model_id: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    listed: Mapped[bool] = mapped_column(sa.Boolean, server_default=sa.true())
    off: Mapped[bool] = mapped_column(sa.Boolean)
    by_id: Mapped[str] = mapped_column(sa.String(64))
    # The actor's label; "" where no person acted.
    by: Mapped[str] = mapped_column(sa.String(320))
    at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))


class ModelDefaultChoice(Base):
    """The default an administrator chose, or the one kept at the upgrade (``kept``): one row, ``id`` 1."""

    __tablename__ = "model_default_choice"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(255))
    model_provider: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    model_id: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    listed: Mapped[bool] = mapped_column(sa.Boolean, server_default=sa.true())
    kept: Mapped[bool] = mapped_column(sa.Boolean)
    by_id: Mapped[str] = mapped_column(sa.String(64))
    by: Mapped[str] = mapped_column(sa.String(320))
    at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))


class ModelChoiceEvent(Base):
    """Append-only; ``max(sequence)`` versions the stored choices."""

    __tablename__ = "model_choice_events"

    sequence: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=True)
    action: Mapped[str] = mapped_column(sa.String(16))
    name: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    actor_id: Mapped[str] = mapped_column(sa.String(64))
    actor: Mapped[str] = mapped_column(sa.String(320))
    at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
