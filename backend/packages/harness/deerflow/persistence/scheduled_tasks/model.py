from __future__ import annotations

from collections.abc import Collection
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import JSON, BigInteger, DateTime, Integer, String, Text, exists, or_, select
from sqlalchemy.orm import Mapped, aliased, mapped_column, validates

from deerflow.persistence.base import Base

# The kinds of task that a run of the agent carries out. ``context_mode`` names
# the kind; what is written for runs looks at these and leaves any other alone.
RUN_CONTEXT_MODES: frozenset[str] = frozenset({"fresh_thread_per_run", "reuse_thread"})
# A task a synth carries out as an assignment. It has a row in
# ``scheduled_task_details``, and each of its times one in ``scheduled_task_pieces``.
SYNTH_CONTEXT_MODE = "agent_work"
# For what concerns a person's account, whoever does the task.
ALL_CONTEXT_MODES: frozenset[str] = RUN_CONTEXT_MODES | {SYNTH_CONTEXT_MODE}


class ScheduledTaskRow(Base):
    __tablename__ = "scheduled_tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    thread_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    origin_thread_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    goal_objective: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The user's normalized "stop when ..." rule; never part of ``prompt``.
    stop_condition: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Optional additional Feishu group; keep the reference after disconnection.
    notification_group_connection_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    max_runs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    standing_notes: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    context_mode: Mapped[str] = mapped_column(String(32), default="fresh_thread_per_run")
    assistant_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    title: Mapped[str] = mapped_column(String(255))
    prompt: Mapped[str] = mapped_column(Text)
    schedule_type: Mapped[str] = mapped_column(String(16))
    schedule_spec: Mapped[dict] = mapped_column(JSON, default=dict)
    timezone: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="enabled", index=True)
    overlap_policy: Mapped[str] = mapped_column(String(16), default="enqueue")
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    web_notice: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    unrecorded_scheduled_failure: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    run_count: Mapped[int] = mapped_column(Integer, default=0)
    last_occurrence_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    # Occurrences with occurrence_seq <= this value never count toward the
    # unmet streak (moved by goal, prompt, stop-condition and note edits).
    unmet_streak_after_seq: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    # When ``prompt`` last became what it is: the conversation that a launch
    # makes begins then. Only the validator below and ``create`` set it.
    prompt_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @validates("prompt")
    def _keep_when_the_prompt_changed(self, _key: str, prompt: str) -> str:
        # Read past the attribute: an expired one would load from the database here.
        if self.__dict__.get("prompt") != prompt:
            self.prompt_changed_at = datetime.now(UTC)
        return prompt


def shown_to(kinds: Collection[str], context_mode: str) -> bool:
    """Whether a view of these kinds shows a task of kind ``context_mode``.

    A kind no worker knows is shown with the runs: its owner still sees it, and
    turning the account off still holds it.
    """
    return context_mode in kinds or (context_mode != SYNTH_CONTEXT_MODE and not RUN_CONTEXT_MODES.isdisjoint(kinds))


def task_shown_to(kinds: Collection[str]):
    """``shown_to`` as a SQL condition on ``ScheduledTaskRow``."""
    kind = ScheduledTaskRow.context_mode
    return kind.in_(kinds) if RUN_CONTEXT_MODES.isdisjoint(kinds) else or_(kind.in_(kinds), kind != SYNTH_CONTEXT_MODE)


def occurrence_is_of(run, kinds: Collection[str]):
    """SQL condition: ``run`` is an occurrence of a task of these kinds.

    An occurrence whose task is gone has no kind left; it stays with the runs,
    whose recovery and queue clear it away.
    """
    task = aliased(ScheduledTaskRow)
    own_task = select(task.id).where(task.id == run.task_id)
    of_kind = exists(own_task.where(task.context_mode.in_(kinds)))
    return of_kind if RUN_CONTEXT_MODES.isdisjoint(kinds) else or_(of_kind, ~exists(own_task))


class ScheduledTaskRunStatus(StrEnum):
    """Canonical status vocabulary for scheduled-task occurrences."""

    QUEUED = "queued"
    LAUNCHING = "launching"
    RUNNING = "running"
    SUCCESS = "success"
    UNMET = "unmet"
    FAILED = "failed"
    SKIPPED = "skipped"
    INTERRUPTED = "interrupted"


# Status constants - shared between scheduled_tasks and scheduled_task_runs
# to avoid circular import and ensure consistency.
# Import these from deerflow.persistence.scheduled_tasks.model in both modules.
TERMINAL_RUN_STATUSES: frozenset[str] = frozenset(
    {
        ScheduledTaskRunStatus.SUCCESS,
        ScheduledTaskRunStatus.UNMET,
        ScheduledTaskRunStatus.FAILED,
        ScheduledTaskRunStatus.SKIPPED,
        ScheduledTaskRunStatus.INTERRUPTED,
    }
)
ACTIVE_RUN_STATUSES: frozenset[str] = frozenset(
    {
        ScheduledTaskRunStatus.QUEUED,
        ScheduledTaskRunStatus.LAUNCHING,
        ScheduledTaskRunStatus.RUNNING,
    }
)

# Parent task lifecycle: a live task can still run (or be resumed); a terminal
# one is finished. Defined here, next to the run statuses, so the finalization
# module can use them without importing ``scheduled_tasks.sql`` (import cycle).
TERMINAL_TASK_STATUSES: frozenset[str] = frozenset({"completed", "failed", "cancelled"})
LIVE_TASK_STATUSES: frozenset[str] = frozenset({"enabled", "running", "paused"})

# Parent ``once`` task status projected from a terminal occurrence status.
# Shared by the completion path and both recovery paths so the mapping
# cannot drift between them.
ONCE_TASK_STATUS_BY_RUN_STATUS: dict[str, str] = {
    "success": "completed",
    "failed": "failed",
    "unmet": "failed",
    "interrupted": "cancelled",
    "skipped": "cancelled",
}
