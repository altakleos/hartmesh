"""A cleared memory does not learn old conversations again, whatever backend holds it.

Clearing a person's memory records when (``persistence/memory_clearings.py``); a synth's
memory keeps the time in its own row. Every hand-over of a conversation to a memory reads
that record and passes it to ``messages_to_learn``, which leaves out what is older. A save
that was on its way is checked once more as it stores (``still_to_learn``).

Importing into a memory and deleting a custom agent clear it too, once that was done. Both go
through ``change_recorded``, so that no save finds the one without the other.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import Awaitable, Callable, Iterable, Sequence
from datetime import datetime
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage
from sqlalchemy.exc import SQLAlchemyError

from deerflow.agent_instances.conversations import execution_of
from deerflow.agents.memory.manager import MemoryConflictError, MemoryCorruptionError, MemoryManager
from deerflow.config.memory_config import get_memory_config
from deerflow.persistence.engine import ask_engine_loop, open_session_factory, run_on_engine_loop
from deerflow.persistence.memory_clearings import Clearing, MemoryClearings, read_in
from deerflow.runtime.user_context import resolve_runtime_user_id
from deerflow.utils.file_io import await_drained
from deerflow.utils.messages import ACCEPTED_AT_KEY, accepted_time

logger = logging.getLogger(__name__)

# How long a hand-over or a save waits for the record. Without an answer nothing is learned.
_READ_SECONDS = 5.0
# A record that could not be read is like one that is still being made: it is not known what counts.
_NOT_KNOWN = Clearing(None, under_way=True)
# With one of these a backend says that it stored nothing of an import, unless its ``nothing_stored`` is false.
# After any other error it may have, unless its ``nothing_stored`` is true.
_NOT_IMPORTED = (NotImplementedError, ValueError, MemoryConflictError, MemoryCorruptionError)
# Written with every change of a document. Alone they are none: a memory never used gets them from an empty import.
_BOOKKEEPING = {"version", "revision", "lastUpdated"}


def _times(messages: Iterable[BaseMessage]) -> list[datetime | None]:
    """When what each message belongs to was accepted; ``None`` for what has no time, which counts as older.

    A human message opens a group and everything up to the next one goes with it. Without the
    key it is either from before messages carried a time or a note the host wrote for itself.
    Such a note is hidden or has a name, and opens nothing.
    """
    times, current = [], None
    for message in messages:
        if isinstance(message, HumanMessage):
            kwargs = message.additional_kwargs
            if ACCEPTED_AT_KEY in kwargs or not (message.name or kwargs.get("hide_from_ui")):
                current = accepted_time(kwargs.get(ACCEPTED_AT_KEY))
        times.append(current)
    return times


def _is_older(time: datetime | None, clearing: Clearing) -> bool:
    return clearing.cleared_at is not None and (time is None or time <= clearing.cleared_at)


def _with_time(message: BaseMessage, time: datetime | None) -> BaseMessage:
    """The copy a memory gets: a reply says when what it answers was accepted, since a backend may drop the question."""
    if accepted_time(message.additional_kwargs.get(ACCEPTED_AT_KEY)) == time:
        return message
    said = time.isoformat() if time is not None else None
    return message.model_copy(update={"additional_kwargs": {**message.additional_kwargs, ACCEPTED_AT_KEY: said}})


def messages_to_learn(messages: Sequence[BaseMessage], clearing: Clearing | None, *, conversation: Sequence[BaseMessage] = ()) -> list[BaseMessage]:
    """Leave out of *messages* what was accepted before their memory was cleared. The one place that does.

    Pass them as they stand in the conversation, before anything else is taken out. If only
    a part of it is handed over, *conversation* is the whole, which says what a reply
    belongs to when the message it answers is not in that part. ``None`` for *clearing*:
    no database of the host, so nothing can have been recorded.
    """
    if clearing is None:
        return list(messages)
    if clearing.under_way:
        return []
    by_id = dict(zip([message.id for message in conversation], _times(conversation), strict=True))
    if None in by_id or len(by_id) != len(conversation) or any(message.id not in by_id for message in messages):
        times = _times(messages)
    else:
        times = [by_id[message.id] for message in messages]
    return [_with_time(message, time) for message, time in zip(messages, times, strict=True) if not _is_older(time, clearing)]


def _ask(user_id: str, agent_name: str | None) -> Callable[[], Awaitable[Clearing]] | None:
    sf = open_session_factory()
    return None if sf is None else lambda: MemoryClearings(sf).read(user_id, agent_name)


def _unreadable(error: Exception) -> Clearing:
    logger.warning("Nothing of this conversation is handed to memory: whether that memory was cleared could not be read (%s)", type(error).__name__)
    return _NOT_KNOWN


def memory_of_run(runtime: Any, host_memory: Callable[[], MemoryManager]) -> tuple[MemoryManager | None, Clearing | None]:
    """The memory a run learns into, called off the loop, and for a synth's what holds for it.

    A synth's memory and its clearing are one row: if it cannot be read, there is no memory
    for this hand-over and the run goes on. A person's clearing is for the caller to read.
    """
    # Here and not above: it brings the default backend with it, and that reads files.
    from deerflow.agent_instances.memory import runtime_memory_manager, synth_clearing

    try:
        manager = runtime_memory_manager(runtime, host_memory)
    except (SQLAlchemyError, OSError) as error:
        if execution_of(runtime) is None:
            raise
        _unreadable(error)
        return None, None
    return manager, synth_clearing(manager)


async def read_clearing(user_id: str, agent_name: str | None) -> Clearing | None:
    """What holds for one memory of a person, for a hand-over. Never raises: what is not known hands over nothing."""
    try:
        ask = _ask(user_id, agent_name)
        if ask is None:
            return None
        return await ask_engine_loop(ask, timeout=_READ_SECONDS)
    except Exception as error:  # noqa: BLE001 -- the run goes on; the next one hands everything over
        return _unreadable(error)


async def clearing_for_flush(runtime: Any, agent_name: str | None) -> Clearing | None:
    """When the memory of this run was cleared, for ``SummarizationEvent.clearing``.

    ``None`` for a synth's run too: its memory says so itself.
    """
    if not get_memory_config().enabled or execution_of(runtime) is not None:
        return None
    return await read_clearing(resolve_runtime_user_id(runtime), agent_name)


def read_clearing_sync(user_id: str, agent_name: str | None) -> Clearing | None:
    """``read_clearing`` for a graph that is run synchronously, on a thread of its own."""
    try:
        ask = _ask(user_id, agent_name)
        if ask is None:
            return None
        return run_on_engine_loop(ask, timeout=_READ_SECONDS)
    except Exception as error:  # noqa: BLE001 -- as above
        return _unreadable(error)


def still_to_learn(user_id: str | None, agent_name: str | None, messages: list[Any]) -> list[Any] | None:
    """What a save may still store of *messages*, handed over earlier; ``None`` once the account was deleted.

    Asked from a worker thread, before the extraction and again under the lock of the write.
    An unreadable record raises, and then nothing is stored.
    """
    sf = open_session_factory()
    if user_id is None or sf is None:
        return messages

    async def ask() -> Clearing | None:
        # A read can confirm what was left unanswered, which has to be committed.
        async with sf() as session, session.begin():
            return await read_in(session, user_id, agent_name, of_account=True)

    clearing = run_on_engine_loop(ask, timeout=_READ_SECONDS)
    if clearing is None:
        return None
    if clearing.under_way:
        return []
    return [message for message in messages if not _is_older(accepted_time(message.additional_kwargs.get(ACCEPTED_AT_KEY)), clearing)]


def _must_override(manager: MemoryManager, operation: str) -> None:
    if getattr(type(manager), operation, None) is getattr(MemoryManager, operation):
        raise NotImplementedError(f"{operation} not supported by {type(manager).__name__}")


async def clear_recorded[T](manager: MemoryManager, user_id: str, agent_name: str | None, ask_backend: Callable[[], Awaitable[T]]) -> T:
    """Record that a person's memory is cleared, the whole of it without *agent_name*, then ask the backend.

    The record stays if the backend then fails. A backend that cannot clear keeps the memory, so
    it leaves none. Somebody who stops waiting stops neither step.
    """
    _must_override(manager, "clear_memory")

    async def both() -> T:
        sf = open_session_factory()
        if sf is not None:
            await MemoryClearings(sf).record(user_id, agent_name)
        return await ask_backend()

    return await await_drained(both())


async def change_recorded[T](user_id: str, agent_name: str | None, change: Callable[[], Awaitable[T]], was_made: Callable[[T | Exception], Awaitable[bool]]) -> T:
    """Make a change that may clear a person's memory, the whole of it without *agent_name*, as one step with its record.

    From before the change until it is known whether it was made, no save stores into that
    memory and nothing is handed to it. *was_made* is asked with the answer of *change* or its
    error; if it cannot tell, the change counts. So does one whose process died or whose end
    could not be recorded, ten minutes after it began. Somebody who stops waiting stops no step.
    """

    async def counts(outcome: T | Exception) -> bool:
        try:
            return await was_made(outcome)
        except Exception as error:  # noqa: BLE001 -- learning too little can be repaired, learning what was to go cannot
            logger.warning("Whether a memory was changed is not known (%s); it counts as cleared", type(error).__name__)
            return True

    async def finish(clearings: MemoryClearings, token: str, outcome: T | Exception) -> None:
        made = await counts(outcome)
        try:
            await (clearings.confirm if made else clearings.withdraw)(token)
        except Exception as error:  # noqa: BLE001 -- the change is made or refused, and that is the answer
            logger.warning("The end of a change of a memory could not be recorded (%s). It learns nothing for ten minutes, and then counts as cleared", type(error).__name__)

    async def whole() -> T:
        sf = open_session_factory()
        if sf is None:
            return await change()
        clearings = MemoryClearings(sf)
        token = await clearings.begin(user_id, agent_name)
        try:
            result = await change()
        except Exception as error:
            await finish(clearings, token, error)
            raise
        await finish(clearings, token, result)
        return result

    return await await_drained(whole())


async def import_recorded(manager: MemoryManager, user_id: str, agent_name: str | None, ask_backend: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    """Import into a person's memory. It counts as clearing if it was stored and changed something.

    Without *agent_name* the shared summaries are replaced too, which every memory of the
    person can change. Then the whole memory was cleared.
    """
    _must_override(manager, "import_memory")
    before: dict[str, Any] | None = None

    async def change() -> dict[str, Any]:
        nonlocal before
        if open_session_factory() is not None:
            scope = {"agent_name": agent_name} if agent_name is not None else {}
            try:
                # A copy: a backend may answer with the document that it is about to change.
                before = await asyncio.to_thread(lambda: copy.deepcopy(manager.get_memory(user_id=user_id, **scope)))
            except Exception as error:  # noqa: BLE001 -- the import itself says what is wrong; if it is stored, it counts
                logger.debug("The memory could not be read before an import (%s)", type(error).__name__)
        return await ask_backend()

    def held(document: dict[str, Any]) -> dict[str, Any]:
        return {name: value for name, value in document.items() if name not in _BOOKKEEPING}

    async def was_made(outcome: dict[str, Any] | Exception) -> bool:
        if isinstance(outcome, Exception):
            if getattr(outcome, "nothing_stored", isinstance(outcome, _NOT_IMPORTED)):
                return False
            # Nothing is stored for a deleted account, and no record is made of it.
            async with open_session_factory()() as session:
                return await read_in(session, user_id, of_account=True) is not None
        return before is None or held(outcome) != held(before)

    return await change_recorded(user_id, agent_name, change, was_made)
