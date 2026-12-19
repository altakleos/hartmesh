import math

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: The tools ``deerflow.community.search_guard`` holds to one rule, whichever
#: company serves them. Their entry may give ``timeout``: seconds for a whole call.
GUARDED_TOOLS = ("web_search", "image_search", "web_fetch")
TIMEOUT_RANGE = (1.0, 120.0)


def timeout_problem(value: object) -> str | None:
    """Why ``value`` cannot be such an entry's ``timeout``, or None when it can."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return "must be a number of seconds"
    try:
        seconds = float(value)
    except ValueError:
        return "must be a number of seconds"
    low, high = TIMEOUT_RANGE
    if not math.isfinite(seconds) or not low <= seconds <= high:
        return f"must be from {low:g} to {high:g} seconds"
    return None


class ToolGroupConfig(BaseModel):
    """Config section for a tool group"""

    name: str = Field(..., description="Unique name for the tool group")
    model_config = ConfigDict(extra="allow")


class ToolConfig(BaseModel):
    """Config section for a tool"""

    name: str = Field(..., description="Unique name for the tool")
    group: str = Field(..., description="Group name for the tool")
    use: str = Field(
        ...,
        description="Variable name of the tool provider(e.g. deerflow.sandbox.tools:bash_tool)",
    )
    # An entry holds keys: an error about it never prints the entry.
    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)

    @model_validator(mode="after")
    def _check_timeout(self) -> "ToolConfig":
        # Reported like any other wrong field of an entry: by name and rule, never the value.
        if self.name in GUARDED_TOOLS and "timeout" in (self.model_extra or {}):
            problem = timeout_problem(self.model_extra["timeout"])
            if problem is not None:
                raise ValueError(f"timeout {problem}")
        return self
