"""Server access questions by resource. Use the question for the action and its context."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from deerflow.agent_instances import agent_access as synths
    from deerflow.agent_instances import task_access as tasks


def __getattr__(name: str):
    """Load SQL policies only when asked. File and run stores also import this package."""
    if name == "synths":
        from deerflow.agent_instances import agent_access

        return agent_access
    if name == "tasks":
        from deerflow.agent_instances import task_access

        return task_access
    raise AttributeError(name)


__all__ = ["synths", "tasks"]
