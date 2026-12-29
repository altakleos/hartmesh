"""Bounded human commands. Execution and outcome reporting have separate host-only contracts."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, StringConstraints, WrapValidator, field_validator, model_validator

from deerflow.agent_instances import timed_tasks
from deerflow.config.work_policy import WorkPriority
from deerflow.utils.storable_text import without_nul
from deerflow.utils.thread_id import validate_thread_id

Key = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
Revision = Annotated[int, Field(strict=True, ge=1, le=2147483647)]
# A synth's own report comes through no route that could clean it. The cleaning stands
# last, so it runs first and the text's own rules keep their released answers.
Statement = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096), BeforeValidator(lambda said: without_nul(said) if isinstance(said, str) else said)]


def may_be_empty(value, handler):
    return "" if timed_tasks.SYNTH_TASKS_READY and isinstance(value, str) and not value.strip() else handler(value)


# What a person says of when the work is done. Empty, the work is measured against its words alone.
FinishLine = Annotated[Statement, WrapValidator(may_be_empty)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkSource(StrictModel):
    kind: Literal["space_file"] = "space_file"
    space_id: Key
    path: str = Field(min_length=1, max_length=1024)

    @field_validator("path")
    @classmethod
    def relative_path(cls, value):
        if value.startswith("/") or "\\" in value or any(ord(c) < 32 or ord(c) == 127 for c in value) or any(part in {"", ".", ".."} for part in value.split("/")):
            raise ValueError("A canonical relative file path is required")
        return value


class WorkResolution(StrictModel):
    actor_kind: Literal["human"]
    actor_id: str = Field(min_length=1, max_length=128)
    statement: Statement


class WorkBlocker(StrictModel):
    id: Key
    revision: Revision
    assignment_revision: Revision
    kind: Literal["information", "decision"]
    question: Statement
    sources: list[WorkSource] = Field(default_factory=list, max_length=16)
    resolution: WorkResolution | None = None


class WorkOutcome(StrictModel):
    id: Key
    attempt_id: Key
    assignment_revision: Revision
    statement: Statement
    evidence_revision: Revision
    sources: list[WorkSource] = Field(default_factory=list, max_length=16)


class WorkReview(StrictModel):
    actor_kind: Literal["human"]
    actor_id: str = Field(min_length=1, max_length=128)
    assignment_revision: Revision
    outcome_id: Key
    evidence_revision: Revision
    basis: Literal["outcome_statement"]
    current_contents: Literal["not_checked"]
    note: Statement | None = None
    accepted_at: datetime


class AssignmentFields(StrictModel):
    objective: Statement | None = None
    success_criteria: FinishLine | None = None
    responsibility: str | None = Field(default=None, min_length=1, max_length=64)
    priority: WorkPriority | None = None
    due_at: datetime | None = None
    review_required: StrictBool | None = None
    sources: list[WorkSource] | None = Field(default=None, max_length=16)

    @field_validator("due_at")
    @classmethod
    def aware_date(cls, value):
        if value is not None:
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("Due targets require a timezone")
            return value.astimezone(UTC)
        return value


class ConversationFiles(StrictModel):
    """Files of one conversation's folder, by their paths in it."""

    thread_id: str = Field(min_length=1, max_length=64)
    paths: list[Annotated[str, Field(min_length=1, max_length=1024)]] = Field(min_length=1, max_length=16)

    @field_validator("thread_id")
    @classmethod
    def valid_thread(cls, value):
        validate_thread_id(value)
        return value

    @field_validator("paths")
    @classmethod
    def relative_paths(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Each file is named once")
        return [WorkSource.relative_path(path) for path in value]


class WordsFrom(StrictModel):
    """Where a new task's words were taken from: a task, an assignment or a conversation."""

    task_id: str | None = Field(default=None, min_length=1, max_length=64)
    work_id: Key | None = None
    # The conversation in which the words were proposed.
    thread_id: str | None = Field(default=None, min_length=1, max_length=64)
    # The words are the synth's suggestion on the assignment in ``work_id``.
    suggestion: StrictBool = False
    # Which texts are sent as they were there.
    unaltered: list[Literal["words", "done"]] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def one_source(self):
        if sum(named is not None for named in (self.task_id, self.work_id, self.thread_id)) != 1 or self.suggestion and self.work_id is None:
            raise ValueError("Name one source for the words")
        return self


class DelegateWork(AssignmentFields):
    operation_id: Key
    objective: Statement
    success_criteria: FinishLine
    conversation_files: ConversationFiles | None = None
    words_from: WordsFrom | None = None

    @model_validator(mode="after")
    def bounded_sources(self):
        if self.conversation_files is not None and len(self.sources or []) + len(self.conversation_files.paths) > 16:
            raise ValueError("A task names at most 16 files")
        return self


class RequestBasis(StrictModel):
    id: Key
    revision: Revision
    request_revision: Revision
    response_ids: list[Key] = Field(default_factory=list, max_length=200)


class WorkCommand(AssignmentFields):
    operation_id: Key
    expected_revision: Revision
    expected_assignment_revision: Revision
    action: Literal["edit", "cancel", "stop", "reopen", "changes_requested", "reconcile_mandate", "reconcile_attempt", "accept", "input", "decide"]
    note: Statement | None = None
    outcome_id: Key | None = None
    evidence_revision: Revision | None = None
    basis: Literal["outcome_statement"] | None = None
    acknowledge_unchecked_sources: StrictBool = False
    blocker_id: Key | None = None
    blocker_revision: Revision | None = None
    request_basis: RequestBasis | None = None
    attempt_id: Key | None = None
    containment_operation_id: Key | None = None

    @model_validator(mode="after")
    def action_fields(self):
        assignment = set(AssignmentFields.model_fields)
        review = {"outcome_id", "evidence_revision", "basis", "acknowledge_unchecked_sources"}
        blocker = {"blocker_id", "blocker_revision"}
        supplied = self.model_fields_set
        allowed = {"operation_id", "expected_revision", "expected_assignment_revision", "action", "note"}
        if self.action in {"decide", "accept"}:
            allowed.add("request_basis")
        if self.action == "edit":
            allowed |= assignment
            if not supplied & assignment:
                raise ValueError("A change to the task is required")
            for key in ("objective", "success_criteria", "priority", "review_required", "sources"):
                if key in supplied and getattr(self, key) is None:
                    raise ValueError(f"{key} cannot be null")
        elif self.action == "stop":
            allowed.add("attempt_id")
            if not self.attempt_id:
                raise ValueError("Stop names the exact attempt")
        elif self.action == "reconcile_attempt":
            allowed |= {"attempt_id", "containment_operation_id"}
            if not self.attempt_id or not self.containment_operation_id or not self.note:
                raise ValueError("Attempt reconciliation needs exact containment and an effects-review note")
        elif self.action == "accept":
            allowed |= review
            if not self.outcome_id or self.evidence_revision is None or self.basis is None or not self.acknowledge_unchecked_sources:
                raise ValueError("Acceptance requires the exact outcome and explicit unchecked-content acknowledgement")
        elif self.action in {"input", "decide"}:
            allowed |= blocker
            if not self.blocker_id or self.blocker_revision is None or not self.note:
                raise ValueError("Input requires the exact blocker and a statement")
        if supplied - allowed:
            raise ValueError("Fields do not belong to this command")
        if self.action in {"reopen", "changes_requested", "reconcile_mandate"} and not self.note:
            raise ValueError("This transition requires a note")
        return self
