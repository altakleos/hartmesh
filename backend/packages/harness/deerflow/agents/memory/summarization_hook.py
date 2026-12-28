"""Hooks fired before summarization removes messages from state."""

from __future__ import annotations

import dataclasses
import logging

from deerflow.agents.memory import get_memory_manager
from deerflow.agents.memory.clearings import memory_of_run, messages_to_learn, read_clearing_sync
from deerflow.agents.memory.locale import with_memory_locale
from deerflow.agents.memory.manager import takes_argument
from deerflow.agents.middlewares.memory_middleware import redact_queued_messages
from deerflow.agents.middlewares.summarization_middleware import SummarizationEvent
from deerflow.config.memory_config import get_memory_config
from deerflow.config.pii_redaction_config import PiiRedactionConfig
from deerflow.runtime.user_context import resolve_runtime_user_id
from deerflow.utils.messages import own_messages_for_memory

logger = logging.getLogger(__name__)


def memory_flush_hook(event: SummarizationEvent, pii_redaction_config: PiiRedactionConfig | None = None) -> None:
    """Flush messages about to be summarized into the memory queue.

    Thin, backend-agnostic entry: only the ``enabled`` + ``thread_id`` gate
    and ``user_id`` resolution live here. The backend (via
    ``manager.add_nowait``) does the filtering, human/AI validation, and
    correction/reinforcement detection. The queued payload is redacted at
    this boundary (#3190 vector 5): compaction removes these messages from
    state right after, so the later after-agent redaction cannot repair a
    raw batch queued here.
    """
    if not get_memory_config().enabled or not event.thread_id:
        return

    user_id = resolve_runtime_user_id(event.runtime)
    manager, clearing = memory_of_run(event.runtime, get_memory_manager)
    if manager is None:
        return
    if clearing is None:
        clearing = event.clearing() if event.clearing is not None else read_clearing_sync(user_id, event.agent_name)
    going = messages_to_learn(event.messages_to_summarize, clearing, conversation=event.conversation)
    messages = own_messages_for_memory(going, event.imported_history)
    if not messages:
        return
    event = dataclasses.replace(event, conversation=tuple(messages_to_learn(event.conversation, clearing)))

    add_nowait = manager.add_nowait
    redacted, conversation = None, {}
    if event.conversation and takes_argument(add_nowait, "conversation"):
        redacted, conversation = _redact_in_order(messages, event, pii_redaction_config)
    if redacted is None:
        redacted = redact_queued_messages(messages, pii_redaction_config)
    add_nowait(
        event.thread_id,
        with_memory_locale(redacted, getattr(event.runtime, "context", None)),
        agent_name=event.agent_name,
        user_id=user_id,
        **conversation,
    )


def _redact_in_order(messages: list, event: SummarizationEvent, pii_redaction_config: PiiRedactionConfig | None) -> tuple[list | None, dict[str, list]]:
    """Redact the whole conversation in its order, for a backend that looks there for how far it learned.

    Somebody waits for a compaction, so ``messages`` are taken out of it, not redacted once
    more. The first value is ``None`` when they cannot be told apart in it by id. A failure
    must not cost the messages that go: the backend then gets no order and learns all of them.
    """
    try:
        going = {message.id: message for message in messages if message.id}
        if len(going) != len(messages):
            going = {}  # Two share an id, or one has none: by id, one could be taken for another.
        # The very messages that go: what is added to a copied conversation can differ between the two lists.
        ordered = [going.get(message.id, message) for message in own_messages_for_memory(list(event.conversation), event.imported_history)]
        conversation = redact_queued_messages(ordered, pii_redaction_config)
    except Exception:
        logger.warning("The order of a compacted conversation is not known to the memory (thread=%s)", event.thread_id, exc_info=True)
        return None, {}
    by_id = {before.id: after for before, after in zip(ordered, conversation, strict=True)}
    if going and len(by_id) == len(ordered) and all(message.id in by_id for message in messages):
        return [by_id[message.id] for message in messages], {"conversation": conversation}
    return None, {"conversation": conversation}
