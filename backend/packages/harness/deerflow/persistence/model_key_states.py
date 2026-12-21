"""Keys, and models through a key, in a state: one row for each subject, and the record of every change.

The Gateway writes both (``app.gateway.provider_keys.key_states``) and holds
what the rows say in ``deerflow.config.key_states``. Neither table holds key
material: a provider's key is named by its setting, a company's key by its id,
and ``key_digest`` tells only whether the setting still has the value it had.
"""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base


class ModelKeyState(Base):
    __tablename__ = "model_key_states"
    __table_args__ = (sa.UniqueConstraint("key_kind", "key_ref", "model", name="uq_model_key_states_subject"),)

    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    # ``company`` (``key_ref`` is the key's id) or ``provider`` (``key_ref`` is its setting).
    key_kind: Mapped[str] = mapped_column(sa.String(16))
    key_ref: Mapped[str] = mapped_column(sa.String(128))
    # A provider's key only: an HMAC of the setting's value, under a key derived from the store's secret.
    key_digest: Mapped[str | None] = mapped_column(sa.String(64))
    # The model identifier sent in calls; "" when the whole key is marked.
    model: Mapped[str] = mapped_column(sa.String(255), default="")
    provider: Mapped[str | None] = mapped_column(sa.String(64))
    kind: Mapped[str] = mapped_column(sa.String(16))
    began_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    due_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    wait_minutes: Mapped[int] = mapped_column(sa.Integer)
    checked_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class ModelKeyNote(Base):
    """A key that refused a probe, as it refused a person's message, with no sign to say why.

    Unlike a state, it takes the key out of no line. It holds the model
    provider's HTTP status and code (scrubbed of keys, as ``call_failures``
    reads them), never its words.
    """

    __tablename__ = "model_key_notes"
    __table_args__ = (sa.UniqueConstraint("key_kind", "key_ref", name="uq_model_key_notes_key"),)

    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    key_kind: Mapped[str] = mapped_column(sa.String(16))
    key_ref: Mapped[str] = mapped_column(sa.String(128))
    # As a state's: whether a provider's key still has the value it had.
    key_digest: Mapped[str | None] = mapped_column(sa.String(64))
    # The model the probe was sent to.
    model: Mapped[str] = mapped_column(sa.String(255), default="")
    provider: Mapped[str | None] = mapped_column(sa.String(64))
    began_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    status: Mapped[int | None] = mapped_column(sa.Integer)
    code: Mapped[str | None] = mapped_column(sa.String(64))


class ModelKeyStateEvent(Base):
    """Append-only: the largest ``id`` is the version of the states it ends at."""

    __tablename__ = "model_key_state_events"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=True)
    key_kind: Mapped[str] = mapped_column(sa.String(16))
    key_ref: Mapped[str] = mapped_column(sa.String(128))
    model: Mapped[str] = mapped_column(sa.String(255), default="")
    kind: Mapped[str] = mapped_column(sa.String(16))
    # ``began``, ``ended`` or ``changed``.
    action: Mapped[str] = mapped_column(sa.String(16))
    # ``check``, ``operator``, ``replaced`` or ``removed``.
    by: Mapped[str] = mapped_column(sa.String(16))
    at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
