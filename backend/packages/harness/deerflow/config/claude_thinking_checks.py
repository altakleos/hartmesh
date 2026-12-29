"""Which Claude models refuse earlier thinking whose beginning changed, and which addresses can be asked to drop it.

From https://platform.claude.com/docs/en/build-with-claude/preserved-thinking/prefix-checks

Add a new model to its side when it is released. A name on neither side is
taken to check. These are constants, not a data file, because a client is
first imported while a model is built, which can be on the event loop.
"""

# The beta that carries the setting ``prefix_mismatch_behavior``.
BINDING_BETA = "thinking-binding-controls-2026-08-01"

MODELS_WITH_CHECK = (
    "claude-haiku-5-5",
    "claude-sonnet-5-5",
    "claude-sonnet-5-6",
    "claude-opus-5-5",
    "claude-opus-5-6",
    "claude-fable-5-1",
    "claude-fable-5-2",
    "claude-mythos-5-1",
    "claude-mythos-5-2",
)

MODELS_WITHOUT_CHECK = (
    "claude-3-haiku",
    "claude-3-sonnet",
    "claude-3-opus",
    "claude-3-5-haiku",
    "claude-3-5-sonnet",
    "claude-3-7-sonnet",
    "claude-haiku-4-5",
    "claude-sonnet-4",
    "claude-sonnet-4-5",
    "claude-sonnet-4-6",
    "claude-sonnet-5",
    "claude-opus-4",
    "claude-opus-4-1",
    "claude-opus-4-5",
    "claude-opus-4-6",
    "claude-opus-4-7",
    "claude-opus-4-8",
    "claude-opus-5",
    "claude-fable-5",
    "claude-mythos-5",
    "claude-mythos-preview",
)

# Hosts whose documentation says that they take the beta; ``*`` stands for any text.
ADDRESSES = (
    "api.anthropic.com",
    "claude.googleapis.com",
    "*.services.ai.azure.com",
    "aws-external-anthropic.*.api.aws",
    "bedrock-mantle.*.api.aws",
)
