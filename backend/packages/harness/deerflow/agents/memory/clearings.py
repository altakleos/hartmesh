"""A cleared memory does not learn old conversations again, whatever backend holds it.

Clearing a person's memory records when (``persistence/memory_clearings.py``); a synth's
memory keeps the time in its own row. Every hand-over of a conversation to a memory reads
that record and passes it to ``messages_to_learn``, which leaves out what is older. A save
that was on its way is checked once more as it stores (``still_to_learn``).

A backend that keeps each memory under a name gets a new one with every clearing. The read
that says what may be learned says that name too, so what is late lies under an earlier one,
where nobody reads it, and is removed by the next clearing (``removals.py``).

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

from deerflow.agent_instances.conversations import execution_of
from deerflow.agents.memory import manager as host
from deerflow.agents.memory.manager import MemoryConflictError, MemoryCorruptionError, MemoryManager, MemoryManagerError, MemoryNotRemoved
from deerflow.agents.memory.removals import REMOVAL_SECONDS, class_takes_names, empty_default_copy, remove_from, takes_names
from deerflow.config.memory_config import get_memory_config
from deerflow.persistence.engine import ask_engine_loop, open_session_factory, run_on_engine_loop
from deerflow.persistence.memory_clearings import Clearing, MemoryClearings, MemoryState, SynthClearing, read_in
from deerflow.runtime.user_context import resolve_runtime_user_id
from deerflow.utils.file_io import await_drained
from deerflow.utils.messages import ACCEPTED_AT_KEY, SENDER_KIND_KEY, SENDER_KIND_PERSON, SENDER_KIND_STRANGER, accepted_time

logger = logging.getLogger(__name__)

# How long a hand-over or a save waits for the record. Without an answer nothing is learned.
_READ_SECONDS = 5.0
# The same for the look at a conversation's copy: less than a run's start has for all it is given.
_LOOK_SECONDS = 2.0
# A record that could not be read is like one that is still being made: it is not known what counts.
_NOT_KNOWN = Clearing(None, under_way=True)
# With one of these a backend says that it stored nothing of an import, unless its ``nothing_stored`` is false.
# After any other error it may have, unless its ``nothing_stored`` is true.
_NOT_IMPORTED = (NotImplementedError, ValueError, MemoryConflictError, MemoryCorruptionError)
# Written with every change of a document. Alone they are none: a memory never used gets them from an empty import.
_BOOKKEEPING = {"version", "revision", "lastUpdated"}


def _belongs_to(messages: Iterable[BaseMessage]) -> list[tuple[datetime | None, bool]]:
    """When what each message belongs to was accepted, and whether it is a stranger's; ``None`` for what has no time, which counts as older.

    A human message opens a group and everything up to the next one goes with it. Without the
    key it is either from before messages carried a time or a note the host wrote for itself.
    Such a note is hidden or has a name, and opens nothing. What a stranger started ends only
    with the next words of a person, not with what the host adds.
    """
    groups, time, strange = [], None, False
    for message in messages:
        if isinstance(message, HumanMessage):
            kwargs = message.additional_kwargs
            if ACCEPTED_AT_KEY in kwargs or not (message.name or kwargs.get("hide_from_ui")):
                time = accepted_time(kwargs.get(ACCEPTED_AT_KEY))
                kind = kwargs.get(SENDER_KIND_KEY, SENDER_KIND_PERSON)
                strange = kind == SENDER_KIND_STRANGER or (strange and kind != SENDER_KIND_PERSON)
        groups.append((time, strange))
    return groups


def _is_older(time: datetime | None, clearing: Clearing) -> bool:
    return clearing.cleared_at is not None and (time is None or time <= clearing.cleared_at)


def _with_time(message: BaseMessage, time: datetime | None) -> BaseMessage:
    """The copy a memory gets: a reply says when what it answers was accepted, since a backend may drop the question."""
    if accepted_time(message.additional_kwargs.get(ACCEPTED_AT_KEY)) == time:
        return message
    said = time.isoformat() if time is not None else None
    return message.model_copy(update={"additional_kwargs": {**message.additional_kwargs, ACCEPTED_AT_KEY: said}})


def messages_to_learn(messages: Sequence[BaseMessage], clearing: Clearing | SynthClearing | None, *, conversation: Sequence[BaseMessage] = ()) -> list[BaseMessage]:
    """Leave out of *messages* what was accepted before their memory was cleared, and what else *clearing* says teaches nothing. The one place that does.

    Pass them as they stand in the conversation, before anything else is taken out. If only
    a part of it is handed over, *conversation* is the whole, which says what a reply
    belongs to when the message it answers is not in that part. ``None`` for *clearing*:
    no database of the host, so nothing can have been recorded.
    """
    if clearing is None:
        return list(messages)
    if clearing.under_way:
        return []
    by_id = dict(zip([message.id for message in conversation], _belongs_to(conversation), strict=True))
    if None in by_id or len(by_id) != len(conversation) or any(message.id not in by_id for message in messages):
        groups = _belongs_to(messages)
    else:
        groups = [by_id[message.id] for message in messages]
    told = [(message, time, strange) for message, (time, strange) in zip(messages, groups, strict=True)]
    if isinstance(clearing, SynthClearing):
        told = [one for one in told if not one[2]]
        clearing = Clearing(max(filter(None, (clearing.cleared_at, clearing.branched_at)), default=None), under_way=False)
    return [_with_time(message, time) for message, time, _strange in told if not _is_older(time, clearing)]


def _ask(user_id: str, agent_name: str | None, named: bool, write: bool) -> Callable[[], Awaitable[Clearing | MemoryState]] | None:
    sf = open_session_factory()
    if sf is None:
        return None

    async def ask() -> Clearing | MemoryState:
        clearings = MemoryClearings(sf)
        if named:
            found = await clearings.names(user_id, agent_name, write=write, of_account=True)
        else:
            found = await clearings.read(user_id, agent_name, of_account=True)
        # Nothing is learned for a deleted account, whatever the backend.
        return _NOT_KNOWN if found is None else found

    return ask


def unreadable(error: Exception) -> Clearing:
    logger.warning("Nothing of this conversation is handed to memory: whether that memory was cleared could not be read (%s)", type(error).__name__)
    return _NOT_KNOWN


async def read_clearing(user_id: str, agent_name: str | None, *, named: bool = False, write: bool = True) -> Clearing | MemoryState | None:
    """What holds for one memory of a person, for a hand-over; for a backend that takes names (*named*), its names too.

    Without *write* somebody only reads there. Never raises: what is not known hands over nothing.
    """
    try:
        ask = _ask(user_id, agent_name, named, write)
        if ask is None:
            return None
        return await ask_engine_loop(ask, timeout=_READ_SECONDS)
    except Exception as error:  # noqa: BLE001 -- the run goes on; the next one hands over what is still there
        return unreadable(error)


def clearing_for_copy(user_id: str, agent_name: str | None, *, named: bool) -> Clearing | MemoryState:
    """What holds for the copy of a person's memory in a conversation. Raises if it cannot be found out. Called off the loop."""
    ask = _ask(user_id, agent_name, named, False)
    if ask is None:
        raise RuntimeError("There is no record of clearings without a database")
    state = run_on_engine_loop(ask, timeout=_LOOK_SECONDS)
    if state is _NOT_KNOWN:
        raise RuntimeError("The account was deleted")
    return state


def installation_takes_names() -> bool:
    """Whether the installation's backend takes names. Asked of the class, so that none is built for it; called off the loop."""
    return class_takes_names(host.built_manager_class() or host._resolve_manager_class(get_memory_config().manager_class))


async def names_are_taken() -> bool:
    """``installation_takes_names`` on the loop."""
    built = host.built_manager_class()
    # To find a class can mean to import it.
    return class_takes_names(built) if built is not None else await asyncio.to_thread(installation_takes_names)


async def clearing_for_flush(runtime: Any, agent_name: str | None) -> Clearing | MemoryState | None:
    """When the memory of this run was cleared, for ``SummarizationEvent.clearing``.

    ``None`` for a synth's run too: its memory says so itself.
    """
    if not get_memory_config().enabled or execution_of(runtime) is not None:
        return None
    return await read_clearing(resolve_runtime_user_id(runtime), agent_name, named=await names_are_taken())


def read_clearing_sync(user_id: str, agent_name: str | None, *, named: bool = False, write: bool = True) -> Clearing | MemoryState | None:
    """``read_clearing`` for a graph that is run synchronously, on a thread of its own."""
    try:
        ask = _ask(user_id, agent_name, named, write)
        if ask is None:
            return None
        return run_on_engine_loop(ask, timeout=_READ_SECONDS)
    except Exception as error:  # noqa: BLE001 -- as above
        return unreadable(error)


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
    return not_older(messages, clearing)


def not_older(messages: list[Any], clearing: Clearing) -> list[Any]:
    """What a memory with this record may still store of *messages*, whose replies carry a time of their own (``_with_time``)."""
    if clearing.under_way:
        return []
    return [message for message in messages if not _is_older(accepted_time(message.additional_kwargs.get(ACCEPTED_AT_KEY)), clearing)]


def _records_itself(manager: MemoryManager) -> bool:
    """Whether the backend's own transaction changes a memory and records its clearing. Then there is nothing to do here."""
    return getattr(manager, "records_clearings", False) is True


def _must_override(manager: MemoryManager, operation: str) -> None:
    if getattr(type(manager), operation, None) is getattr(MemoryManager, operation):
        raise NotImplementedError(f"{operation} not supported by {type(manager).__name__}")


async def clear_recorded(manager: MemoryManager, user_id: str, agent_name: str | None, ask_backend: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    """Record that a person's memory is cleared, the whole of it without *agent_name*, then ask the backend.

    *manager* is the backend itself, not a memory in it. The record stays if the backend then
    fails. A backend that cannot clear keeps the memory, so it leaves none. Somebody who stops
    waiting stops neither step.

    The memory gets a new name in the same step. Where the backend takes names, it is empty
    from then on; if something could not be removed ``MemoryManagerError`` says so, and the
    next clearing asks for every earlier name again.
    """
    if _records_itself(manager):
        return await await_drained(ask_backend())
    sf = open_session_factory()
    named = sf is not None and takes_names(manager)
    if not named:
        _must_override(manager, "clear_memory")

    async def both() -> dict[str, Any]:
        if sf is not None:
            from deerflow.agents.memory.database_storage import people_in_database

            await MemoryClearings(sf).renew(user_id, agent_name, empty_rows=named and await asyncio.to_thread(people_in_database))
        if not named:
            return await ask_backend()
        await take_out_earlier(manager, user_id, agent_name)
        return {"facts": []}

    return await await_drained(both())


async def take_out_earlier(manager: MemoryManager, user_id: str, agent_name: str | None) -> None:
    """Remove what is kept of a person's memory from before its present name, also in the default backend's files.

    Both are tried. Raises ``MemoryManagerError`` if something may be left.
    """

    async def from_service() -> None:
        names = await MemoryClearings(open_session_factory()).names_so_far(user_id, agent_name)
        if left := await remove_from(manager, names, seconds=REMOVAL_SECONDS):
            raise MemoryNotRemoved(left)

    async def from_files() -> None:
        if not await empty_default_copy(user_id, agent_name):
            raise MemoryManagerError("The default backend's copy of a memory was not emptied")

    failed = [outcome for outcome in await asyncio.gather(from_service(), from_files(), return_exceptions=True) if outcome is not None]
    if failed:
        raise failed[0]


async def change_recorded[T](
    user_id: str,
    agent_name: str | None,
    change: Callable[[], Awaitable[T]],
    was_made: Callable[[T | Exception], Awaitable[bool]],
    *,
    renews: bool = False,
    afterwards: Callable[[], Awaitable[None]] | None = None,
) -> T:
    """Make a change that may clear a person's memory, the whole of it without *agent_name*, as one step with its record.

    From before the change until it is known whether it was made, no save stores into that
    memory and nothing is handed to it. *was_made* is asked with the answer of *change* or its
    error; if it cannot tell, the change counts. So does one whose process died or whose end
    could not be recorded, ten minutes after it began. Somebody who stops waiting stops no step.

    With *renews* the memory gets a new name when the change counts. *afterwards* is called
    once that is recorded, if it is known that the change was made; it takes no part in the answer.
    """

    async def counts(outcome: T | Exception) -> bool | None:
        try:
            return await was_made(outcome)
        except Exception as error:  # noqa: BLE001 -- learning too little can be repaired, learning what was to go cannot
            logger.warning("Whether a memory was changed is not known (%s); it counts as cleared", type(error).__name__)
            return None

    async def finish(clearings: MemoryClearings, token: str, outcome: T | Exception) -> None:
        made = await counts(outcome)
        try:
            if made is False:
                await clearings.withdraw(token)
            elif await clearings.confirm(token) is False and made and renews and agent_name is not None:
                # It took so long that a reader answered for it.
                await clearings.deletion_made(user_id, agent_name)
        except Exception as error:  # noqa: BLE001 -- the change is made or refused, and that is the answer
            logger.warning("The end of a change of a memory could not be recorded (%s). It learns nothing for ten minutes, and then counts as cleared", type(error).__name__)
            return
        if made and afterwards is not None:
            await afterwards()

    async def whole() -> T:
        sf = open_session_factory()
        if sf is None:
            return await change()
        clearings = MemoryClearings(sf)
        token = await clearings.begin(user_id, agent_name, renews=renews)
        try:
            result = await change()
        except Exception as error:
            await finish(clearings, token, error)
            raise
        await finish(clearings, token, result)
        return result

    return await await_drained(whole())


async def deletion_ended(user_id: str, agent_name: str, since: datetime | None, thread_id: str | None = None) -> None:
    """To be called before a custom agent is made where there is none: nothing that is left of an earlier one of that name is the new one's.

    *since* and *thread_id* say when the making of this one began. What was said there is its own.
    """
    if (sf := open_session_factory()) is not None:
        await MemoryClearings(sf).finish_deletion(user_id, agent_name, since, thread_id)


def deletion_ended_sync(user_id: str, agent_name: str, runtime: Any) -> None:
    """``deletion_ended`` off the loop, for an agent that is made in a conversation. Its first runs can have taught it something already."""
    if open_session_factory() is None:
        return
    messages = (getattr(runtime, "state", None) or {}).get("messages") or ()
    since = min(filter(None, (accepted_time(message.additional_kwargs.get(ACCEPTED_AT_KEY)) for message in messages)), default=None)
    run_on_engine_loop(lambda: deletion_ended(user_id, agent_name, since, (runtime.context or {}).get("thread_id")), timeout=_READ_SECONDS)


async def deletion_made(user_id: str, agent_name: str) -> bool:
    """Whether the memory was cleared for a deletion of which no record was begun."""
    if (sf := open_session_factory()) is not None:
        return await MemoryClearings(sf).deletion_made(user_id, agent_name)
    return False


async def import_recorded(manager: MemoryManager, user_id: str, agent_name: str | None, ask_backend: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    """Import into a person's memory. It counts as clearing if it was stored and changed something.

    Without *agent_name* the shared summaries are replaced too, which every memory of the
    person can change. Then the whole memory was cleared.
    """
    _must_override(manager, "import_memory")
    if _records_itself(manager):
        return await await_drained(ask_backend())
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
