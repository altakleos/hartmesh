"""Startup configuration for the operator's optional service pack."""

from pydantic import BaseModel, ConfigDict, StrictBool


class ProductPackConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str | None = None
    channel_verification: bool = False
    model_verification: StrictBool = False
