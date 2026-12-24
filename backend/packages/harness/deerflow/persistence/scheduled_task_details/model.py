"""What a scheduled task needs beside its clock when a synth does the work."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base

# ``off_reason``: its new owner has not resumed it, or its synth has no owner.
NEW_OWNER, NO_OWNER = "new_owner", "no_owner"


class ScheduledTaskDetailsRow(Base):
    """A synth's task always has this row, one of the assistant only when it uses a column of it.

    The owner is ``scheduled_tasks.user_id``; ``synth:`` and the synth's id once
    their account was deleted and nobody has the synth yet. Withdrawn is a cancelled task with
    ``withdrawn_at``; off is a paused one with ``off_reason``.
    """

    __tablename__ = "scheduled_task_details"

    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("scheduled_tasks.id", ondelete="CASCADE"), primary_key=True)
    # The synth that does the work; NULL is the assistant.
    instance_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    done_when: Mapped[str | None] = mapped_column(Text, nullable=True)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    responsibility: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Whether a person looks at the result; NULL is as the synth's brief says.
    review: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # Whether a person typed the title. A task without a row has its own.
    own_name: Mapped[bool] = mapped_column(Boolean)
    # Whether all who can use the synth read this and everything made for it, or its owner alone. NULL for a private synth's and the assistant's.
    open_to_everyone: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # Who handed it over; another owner does not change it.
    given_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    given_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Counts the changes, so that a stale form is noticed.
    revision: Mapped[int] = mapped_column(Integer, default=1)
    off_reason: Mapped[str | None] = mapped_column(String(16), nullable=True)
    off_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    previous_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    withdrawn_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A result that ended before this does not wait for the present owner.
    results_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The result the owner opened last.
    opened_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    opened_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ScheduledTaskActRow(Base):
    """What a person did to a synth's task and the answer they got, as assignments keep it.

    A repeated request, whose answer was lost on the way, gets that first answer.
    """

    __tablename__ = "scheduled_task_acts"

    instance_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    operation_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("scheduled_tasks.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(32))
    request: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))


class ScheduledTaskPieceRow(Base):
    """One row for each time (``scheduled_task_runs``) of a synth's task.

    It names people and files, so it goes with the task; the time itself stays,
    as after every deleted schedule.
    """

    __tablename__ = "scheduled_task_pieces"
    # Finds what a task came to last without its whole history.
    __table_args__ = (Index("ix_scheduled_task_pieces_task_id_ended_at", "task_id", "ended_at"),)

    occurrence_id: Mapped[str] = mapped_column(String(64), ForeignKey("scheduled_task_runs.id", ondelete="CASCADE"), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("scheduled_tasks.id", ondelete="CASCADE"))
    # The assignment made for this time; NULL while nothing was made.
    work_id: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True)
    # Whether the task came again when this was made; it holds for the assignment's life.
    repeats: Mapped[bool] = mapped_column(Boolean)
    # The time that was due, which can be long before it was admitted.
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The person who started it by hand; NULL when its time came.
    pressed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    activation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # How many starts were lost before a run existed.
    starts: Mapped[int] = mapped_column(Integer, default=0)
    # A skipped time waits for this assignment, and in it for this attempt,
    # question, answer or asked change. Skips for the same one share a row.
    held_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    held_on: Mapped[str | None] = mapped_column(String(32), nullable=True)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    first_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Written before the work is stopped for having taken too long.
    limit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    limit_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # How it ended. ``paused`` is written before that, with the end of the attempt.
    outcome: Mapped[str | None] = mapped_column(String(24), nullable=True)
    # When its work ended last, also after somebody resumed it, or when it
    # failed without any. NULL: skipped, or taken back before anything began.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Which file is missing, or which refusal it was as its code.
    detail: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)


@dataclass(frozen=True)
class Held:
    """Why a time does not start: the reason's code, the assignment it waits for and what in that."""

    reason: str
    by: str | None = None
    on: str | None = None

    def ends(self, *, repeats: bool) -> bool:
        """After a task's only time nothing would follow, so only a pause of the synth or an open question keeps that from starting.

        With the answer there, or changes asked for, it goes on with that very work instead (``timed_tasks.GOES_ON``).
        """
        return repeats or self.reason in {"synth_paused", "provider_paused", "question"}


@dataclass(frozen=True, kw_only=True)
class NewTaskDetails:
    """What ``ScheduledTaskRepository.create`` writes beside the task, in its transaction."""

    given_by: str
    instance_id: str | None = None
    own_name: bool = True
    done_when: str | None = None
    sources: list[dict] = field(default_factory=list)
    responsibility: str | None = None
    review: bool | None = None
    open_to_everyone: bool | None = None

    def row(self, task_id: str, *, now: datetime) -> ScheduledTaskDetailsRow:
        return ScheduledTaskDetailsRow(
            task_id=task_id,
            instance_id=self.instance_id,
            done_when=self.done_when,
            sources=list(self.sources),
            responsibility=self.responsibility,
            review=self.review,
            open_to_everyone=self.open_to_everyone,
            own_name=self.own_name,
            given_by=self.given_by,
            given_at=now,
            revision=1,
            results_from=now,
        )
