"""Structured model response errors shared by providers and middleware."""

from __future__ import annotations

from langchain_core.messages import AIMessage

# Set in ``response_metadata`` when a streamed reply carried tool calls but ended
# without a finish reason. Read by the model length termination detectors.
STREAM_TRUNCATED_METADATA_KEY = "stream_truncated"
# A cap or refusal can describe an earlier prefix, before the last tool data.
STREAM_TERMINAL_INVALIDATED = "stream_terminal_invalidated"
# Original terminal fields before LangChain concatenates repeated strings.
STREAM_TERMINAL_SIGNALS = "stream_terminal_signals"


class EmptyModelResponseError(RuntimeError):
    """The model completed normally without producing persistent content."""

    code = "EMPTY_RESPONSE"

    def __init__(
        self,
        message: str = "Model returned a completed response with no content",
        *,
        response_message: AIMessage | None = None,
    ) -> None:
        super().__init__(message)
        self.response_message = response_message
