"""Configuration for the custom agents management API and the synth limits."""

from pydantic import BaseModel, Field


class AgentsApiConfig(BaseModel):
    """Configuration for custom-agent and user-profile management routes, and how many synths there may be."""

    synths: int = Field(default=10, ge=0, le=100, description="Synths the company may have (HARTMESH_SYNTHS). 0 turns synths off.")
    synths_per_user: int = Field(default=5, ge=0, le=100, description="Synths one person may own, administrators included (HARTMESH_SYNTHS_PER_USER).")

    enabled: bool = Field(
        default=False,
        description=("Whether to expose the custom-agent management API over HTTP. When disabled, the gateway rejects read/write access to custom agent SOUL.md, config, and USER.md prompt-management routes."),
    )

    @property
    def ai_assistants_per_user(self) -> int:
        """Read-only name of ``synths_per_user`` for the creation path that has not been rewritten yet; no key sets it."""
        return self.synths_per_user


_agents_api_config: AgentsApiConfig = AgentsApiConfig()


def get_agents_api_config() -> AgentsApiConfig:
    """Get the current agents API configuration."""
    return _agents_api_config


def set_agents_api_config(config: AgentsApiConfig) -> None:
    """Set the agents API configuration."""
    global _agents_api_config
    _agents_api_config = config


def load_agents_api_config_from_dict(config_dict: dict) -> None:
    """Load agents API configuration from a dictionary."""
    global _agents_api_config
    _agents_api_config = AgentsApiConfig(**config_dict)


def company_synth_limit() -> int:
    """How many synths the company may have: the value of ``HARTMESH_SYNTHS``, 0 when synths are off."""
    return get_agents_api_config().synths


def per_person_synth_limit() -> int:
    """How many synths one person may own: the value of ``HARTMESH_SYNTHS_PER_USER``. An administrator's assignment is not bound by it."""
    return get_agents_api_config().synths_per_user
