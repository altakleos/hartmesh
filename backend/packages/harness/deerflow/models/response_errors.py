"""Structured model response errors shared by providers and middleware."""

from __future__ import annotations

from enum import StrEnum

from langchain_core.messages import AIMessage

# Set in ``response_metadata`` when a streamed reply carried tool calls but ended
# without a finish reason. Read by the model length termination detectors.
STREAM_TRUNCATED_METADATA_KEY = "stream_truncated"
# A cap or refusal can describe an earlier prefix, before the last tool data.
STREAM_TERMINAL_INVALIDATED = "stream_terminal_invalidated"
# Original terminal fields before LangChain concatenates repeated strings.
STREAM_TERMINAL_SIGNALS = "stream_terminal_signals"
# One value of ``StreamRejection``, beside ``stream_truncated``.
STREAM_REJECTION_REASON = "stream_rejection_reason"


class StreamRejection(StrEnum):
    """Why the calls of a streamed reply did not run. The first fault found counts."""

    NO_FINISH = "no_finish"
    FINISH_UNSUCCESSFUL = "finish_unsuccessful"  # An error, a refusal or an unknown reason.
    FINISH_CONFLICT = "finish_conflict"
    TOOL_DATA_AFTER_FINISH = "tool_data_after_finish"
    COMPLETION_CONFLICT = "completion_conflict"
    CHOICE_CONFLICT = "choice_conflict"
    CALL_ID_CONFLICT = "call_id_conflict"  # One index, two IDs.
    CALL_ID_DUPLICATE = "call_id_duplicate"  # Two indexes, one ID.
    CALL_ID_MISSING = "call_id_missing"
    NAME_MISSING = "name_missing"
    INDEX_MISSING = "index_missing"
    INDEX_INVALID = "index_invalid"
    CUSTOM_CALL = "custom_call"
    ARGUMENTS_INCOMPLETE = "arguments_incomplete"  # Not one whole JSON object.
    MALFORMED_PAYLOAD = "malformed_payload"  # A field of the wrong type.
    RESPONSE_INCONSISTENT = "response_inconsistent"  # Responses API events that disagree.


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
