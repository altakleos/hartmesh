"""What a person sends to give a synth a task, to change it, and to act on it.

Words, files and responsibility have the bounds of an assignment, so that
nothing is kept that a piece of the task could never take.
"""

import re
from typing import Annotated, Any, Literal, TypedDict

from pydantic import AfterValidator, ConfigDict, Field, StrictBool, model_validator

from deerflow.agent_instances.task_name import task_name
from deerflow.agent_instances.work_contract import DelegateWork, FinishLine, Key, Revision, Statement, StrictModel, WordsFrom, WorkSource
from deerflow.persistence.user.directory import clean_display_name

# Why an act on a synth's task, or going on with one of its pieces, is refused.
# ``contracts/synth_task_refusals_contract.json`` lists the same for the screens.
REFUSALS = frozenset(
    {
        "already-answered",
        "already-ended",
        "limit-reached",
        "newer-piece",
        "newer-work",
        "not-giver",
        "not-owner",
        "ownerless",
        "piece-waits",
        "piece-working",
        "private-synth",
        "review-required",
        "source-missing",
        "stop-not-allowed",
        "task-changed",
        "task-finished",
        "task-open",
        "task-withdrawn",
        "timed-task",
        "too-often",
    }
)

ScheduleType = Literal["once", "cron", "interval"]


# A NUL, which PostgreSQL cannot hold, and half a surrogate, which nobody can be sent again.
_NOT_TEXT = re.compile("[\x00\ud800-\udfff]")


def _seen_name(value: str) -> str:
    name = clean_display_name(value)
    if name is None:
        raise ValueError("The name shows nothing")
    return name


def _words_that_name(value: str) -> str:
    if task_name(value) is None:
        raise ValueError("The words show nothing")
    return value


# A longer one is refused, for the cleaning would cut it without a word.
Name = Annotated[str, Field(min_length=1, max_length=200), AfterValidator(_seen_name)]
Words = Annotated[Statement, AfterValidator(_words_that_name)]


class Times(TypedDict, total=False):
    """The one field of each schedule a synth can have. Whatever else is sent is dropped, for every reader of the task would get it."""

    __pydantic_config__ = ConfigDict(extra="ignore")

    cron: Annotated[str, Field(max_length=256)]
    run_at: Annotated[str, Field(max_length=64)]


class TaskAct(StrictModel):
    """Pause, resume, "Run now" or withdraw."""

    operation_id: Key

    @model_validator(mode="before")
    @classmethod
    def only_text(cls, sent):
        """For all that is sent, names of fields included, however deep it stands. The routes have dropped a NUL from free text before."""
        rest = [sent]
        while rest:
            value = rest.pop()
            if isinstance(value, str) and _NOT_TEXT.search(value):
                raise ValueError("The text holds a character that cannot be kept")
            if isinstance(value, dict):
                rest += [*value, *value.values()]
            elif isinstance(value, list):
                rest += value
        return sent


class OpenedTask(StrictModel):
    """``key`` is the one the answer named that was shown."""

    key: str = Field(min_length=1, max_length=64)


class StopOthers(TaskAct):
    """``attempt`` is the key the list gave the work that was shown."""

    attempt: Key


class TurnSwitch(StrictModel):
    """Whether everybody who can use the synth reads the task, or only whoever gave it."""

    open: StrictBool


class MakeAndStart(TaskAct, DelegateWork):
    """An assignment that is started with the same request. Its start is known by the same ``operation_id``."""

    objective: Words
    open_to_everyone: StrictBool = False


class MakeTask(TaskAct):
    instance_id: Key
    objective: Words
    success_criteria: FinishLine | None = None
    sources: list[WorkSource] = Field(default_factory=list, max_length=16)
    responsibility: str | None = Field(default=None, min_length=1, max_length=64)
    # Whether a person looks at the result; null is as the brief says.
    review_required: StrictBool | None = None
    open_to_everyone: StrictBool = False
    # Null names the task after its words.
    name: Name | None = None
    words_from: WordsFrom | None = None
    schedule_type: ScheduleType
    schedule_spec: Times
    timezone: str = Field(min_length=1, max_length=64)


class ChangeTask(TaskAct):
    """Only what is sent changes; null takes away what a task can be without."""

    revision: Revision
    objective: Words | None = None
    success_criteria: FinishLine | None = None
    sources: list[WorkSource] | None = Field(default=None, max_length=16)
    responsibility: str | None = Field(default=None, min_length=1, max_length=64)
    review_required: StrictBool | None = None
    name: Name | None = None
    schedule_type: ScheduleType | None = None
    schedule_spec: Times | None = None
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
