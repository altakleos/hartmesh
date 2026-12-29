"""Anthropic adapter for profiles with sampling restrictions."""

from langchain_anthropic import ChatAnthropic

from deerflow.models.preserved_thinking import PreservedThinking
from deerflow.models.sampling import SamplingFilter


class FilteredChatAnthropic(SamplingFilter, PreservedThinking, ChatAnthropic):
    pass
