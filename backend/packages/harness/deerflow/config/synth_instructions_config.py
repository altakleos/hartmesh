from pydantic import BaseModel, Field


class SynthInstructionsConfig(BaseModel):
    """Writing a new synth's instructions from the words of the person who creates it. Nothing reads it while ``synth_start`` is closed."""

    enabled: bool = Field(default=True, description="Whether the page that creates a synth offers to write its instructions")
    max_chars: int = Field(default=2000, ge=1, description="Maximum number of characters a person may describe the synth with")
    model_name: str | None = Field(default=None, description="Optional model name; without it the default model writes")
