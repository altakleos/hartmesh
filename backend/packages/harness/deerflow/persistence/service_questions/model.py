"""Questions remote services asked the person who started a run (``service_questions``)."""

from datetime import datetime

from sqlalchemy import JSON, DateTime, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base

_JSON = JSON().with_variant(JSONB, "postgresql")


class ServiceQuestionRow(Base):
    """One round of one call's question.

    ``state``: ``open``, ``sending`` (an answer's run holds it: ``claim_run_id``),
    then one of ``answered`` (``choice_kind`` says how), ``expired``,
    ``not_done`` (the replay brought a question the product does not show),
    ``not_answered`` (the asker wrote on instead) and ``held_back`` (the asker has
    kept this tool from the synth since), or ``unknown`` in place of all but an
    accepted approval after an answer that may have reached the service:
    ``answered_at`` of an open question says when an earlier one did. ``stopping``
    is ``sending`` after the asker's choice: its run will say what became of it.
    Delivery is gated on this row's state alone. ``form`` and ``request_state``
    are the service's, and are erased when the question ends.
    """

    __tablename__ = "service_questions"
    __table_args__ = (
        Index("ix_service_questions_thread", "thread_id", "state"),
        Index("ix_service_questions_claim", "claim_run_id"),
        Index("ix_service_questions_requester", "requester_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False)
    incarnation: Mapped[str | None] = mapped_column(String(32))
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    requester_id: Mapped[str] = mapped_column(String(64), nullable=False)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    server: Mapped[str] = mapped_column(String(128), nullable=False)
    service_id: Mapped[str | None] = mapped_column(String(128))
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    connection_binding: Mapped[str] = mapped_column(String(64), nullable=False)
    vendor: Mapped[str] = mapped_column(String(200), nullable=False)
    tool: Mapped[str] = mapped_column(String(256), nullable=False)
    remote_tool: Mapped[str] = mapped_column(String(256), nullable=False)
    tool_call_id: Mapped[str] = mapped_column(String(128), nullable=False)
    arguments: Mapped[dict] = mapped_column(_JSON, nullable=False)
    request_state: Mapped[str | None] = mapped_column(Text)
    form: Mapped[dict | None] = mapped_column(_JSON)
    round: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    claim_run_id: Mapped[str | None] = mapped_column(String(64))
    choice: Mapped[str | None] = mapped_column(String(200))
    choice_label: Mapped[str | None] = mapped_column(String(200))
    choice_kind: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Whose choice ended a question about the company's account: "company", or "synth" for the owner's.
    held_by: Mapped[str | None] = mapped_column(String(16))
