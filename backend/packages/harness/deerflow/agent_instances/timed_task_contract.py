"""What a person sends to give a synth a task, to change it, and to act on it.

Words, files and responsibility have the bounds of an assignment, so that
nothing is kept that a piece of the task could never take.
"""

from typing import Any, Literal

from pydantic import Field, StrictBool, model_validator

from deerflow.agent_instances.work_contract import FinishLine, Key, Revision, Statement, StrictModel, WorkSource

# Why an act on a synth's task, or going on with one of its pieces, is refused.
# ``contracts/synth_task_refusals_contract.json`` lists the same for the screens.
REFUSALS = frozenset({"limit-reached", "newer-piece", "not-owner", "ownerless", "piece-waits", "piece-working", "review-required", "source-missing", "task-changed", "task-finished", "task-withdrawn", "too-often"})

ScheduleType = Literal["once", "cron", "interval"]


class TaskAct(StrictModel):
    """Pause, resume, "Run now" or withdraw."""

    operation_id: Key


class MakeTask(TaskAct):
    instance_id: Key
    objective: Statement
    success_criteria: FinishLine | None = None
    sources: list[WorkSource] = Field(default_factory=list, max_length=16)
    responsibility: str | None = Field(default=None, min_length=1, max_length=64)
    # Whether a person looks at the result; null is as the brief says.
    review_required: StrictBool | None = None
    # Null names the task after its words.
    name: str | None = Field(default=None, min_length=1, max_length=255, pattern=r"^[^\x00]*\S[^\x00]*$")
    schedule_type: ScheduleType
    schedule_spec: dict[str, Any]
    timezone: str = Field(min_length=1, max_length=64)


class ChangeTask(TaskAct):
    """Only what is sent changes; null takes away what a task can be without."""

    revision: Revision
    objective: Statement | None = None
    success_criteria: FinishLine | None = None
    sources: list[WorkSource] | None = Field(default=None, max_length=16)
    responsibility: str | None = Field(default=None, min_length=1, max_length=64)
    review_required: StrictBool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=255, pattern=r"^[^\x00]*\S[^\x00]*$")
    schedule_type: ScheduleType | None = None
    schedule_spec: dict[str, Any] | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def something_changes(self):
        changes = self.changes()
        if not changes:
            raise ValueError("A change is required")
        for key in ("objective", "sources", "schedule_type", "schedule_spec", "timezone"):
            if key in changes and changes[key] is None:
                raise ValueError(f"{key} cannot be null")
        return self

    def changes(self) -> dict[str, Any]:
        return {key: getattr(self, key) for key in self.model_fields_set - {"operation_id", "revision"}}
