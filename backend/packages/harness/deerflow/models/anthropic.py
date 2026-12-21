"""Anthropic adapter for profiles with sampling restrictions."""

from langchain_anthropic import ChatAnthropic

from deerflow.models.sampling import SamplingFilter


class FilteredChatAnthropic(SamplingFilter, ChatAnthropic):
    pass
