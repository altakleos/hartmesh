"""What a message a client writes back keeps of the stored one with its id."""

from typing import Any

from deerflow.agents.memory.lookups import with_lookups_kept
from deerflow.models.response_view import with_services_kept
from deerflow.utils.thinking import with_removals_kept

# Each puts back one thing the reader of the stored message was not given; none
# needs what another puts back, so their order does not matter:
# ``keep(messages, stored)`` returns the messages to write.
_KEEPERS = (with_removals_kept, with_lookups_kept, with_services_kept)


def keep_stored_marks(messages: list[Any], stored: list[Any]) -> list[Any]:
    """``messages`` over ``stored``, with everything the stored messages keep from their readers."""
    for keep in _KEEPERS:
        messages = keep(messages, stored)
    return messages
