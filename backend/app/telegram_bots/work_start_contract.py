"""A saved Start act that names the conversation it was saved for."""

from collections.abc import Mapping

from pydantic import Field, field_validator

from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.utils.thread_id import validate_thread_id


class StartWork(ActivateWork):
    thread_id: str = Field(min_length=1, max_length=64)

    @field_validator("thread_id")
    @classmethod
    def valid_thread(cls, value):
        validate_thread_id(value)
        return value


def activation(body: Mapping) -> ActivateWork:
    """The saved request of an attempt: one started here names its conversation, one started on the web does not."""
    return (StartWork if "thread_id" in body else ActivateWork).model_validate(body)
