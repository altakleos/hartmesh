"""Optional adopted Work policy; business meaning remains in the mandate."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator

from deerflow.config.hidden_characters import without_unseen

ResponsibilityKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
WorkPriority = Literal["low", "normal", "high", "urgent"]


class WorkResponsibility(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: ResponsibilityKey
    label: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def label_can_be_seen(self):
        # Cleaned, never refused: labels are read back from stored settings.
        self.label = without_unseen(self.label, where=f"work_policy: responsibility {self.key!r}: label", stand_in=self.key)
        return self


class WorkPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool = False
    default_priority: WorkPriority = "normal"
    review_required: StrictBool = True
    allow_derived: StrictBool = False
    max_derived_per_activation: int = Field(default=3, ge=1, le=20, strict=True)
    responsibilities: list[WorkResponsibility] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def unique_keys(self):
        if len({item.key for item in self.responsibilities}) != len(self.responsibilities):
            raise ValueError("Responsibility keys must be unique")
        return self
