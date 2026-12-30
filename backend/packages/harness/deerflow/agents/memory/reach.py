"""The one place where the host gets a memory for whoever uses it.

A caller says whose memory it wants and gets a manager for it: a run (``for_run_sync``), a
hand-over of a conversation (``to_learn``), whoever acts for a person (``of_person``) and the
owner of a persistent instance (``of_instance``, ``clear_instance``). What one person has with an
instance is theirs alone (``with_synth``, ``clear_with_synth``; in a run ``with_synth_in_run``).
``remove_names`` is for deletions. A search of several memories, which decides itself who may ask, takes its parts from
here (``agent_instances/memory_search.py``).

Only what concerns the backend itself, not one memory in it, asks ``get_memory_manager``
directly: starting and stopping it and cancelling what waits in it. So do the embedded
client and ``scripts/load_memory_sample.py``, which have no host around them.
``tests/test_one_way_to_a_memory.py`` fails for anybody else in the Gateway and the harness.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any, NamedTuple

from langchain_core.messages import BaseMessage
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from deerflow.agent_instances import owner_gate
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.conversations import execution_of
from deerflow.agents import memory
from deerflow.agents.memory import manager as host
from deerflow.agents.memory.clearings import installation_takes_names, messages_to_learn, names_are_taken, read_clearing, read_clearing_sync, take_out_earlier, unreadable
from deerflow.agents.memory.manager import (
    OTHERS,
    OWN,
    OWN_MEMORY_ONLY_KEY,
    WITH_PERSON,
    InstanceMemoryName,
    MemoryManager,
    MemoryManagerError,
    MemoryName,
    MemoryNotRemoved,
    MemoryReader,
    MemoryReadError,
    PersonInstanceMemoryName,
    PersonMemoryName,
    Readable,
    bound_for,
    reads_others,
)
from deerflow.agents.memory.removals import REMOVAL_SECONDS, remove_from, takes_names, texts
from deerflow.config.memory_config import get_memory_config
from deerflow.config.paths import make_safe_user_id
from deerflow.persistence import memory_items
from deerflow.persistence.engine import open_session_factory
from deerflow.persistence.memory_clearings import Clearing, MemoryState, SynthClearing, instance_names, numbers_with
from deerflow.runtime.run_origin import sender_of_run
from deerflow.utils.file_io import await_drained, run_file_io
from deerflow.utils.messages import ACCEPTED_AT_KEY, SENDER_KIND_STRANGER, accepted_time

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from deerflow.agent_instances.memory import SqlMemoryStorage

# ``agent_instances.memory`` is imported where it is used: it brings the default backend with it,
# and that reads files, while this module may be imported first on the event loop.


def installation() -> MemoryManager:
    """The backend the installation uses, never the memory of a run this is called in. Called off the loop."""
    return host._get_host_memory_manager()


def manages_one_agent(manager: MemoryManager) -> bool:
    """Whether one custom agent's memory can be read and changed by itself in this backend."""
    return getattr(manager, "supports_agent_scoped_management", False) is True or takes_names(manager)


def unbuilt(error: Exception) -> bool:
    """Whether *error* comes of a backend that could not be built, which the log then says.

    Of the error only its class is logged: its message is the service's.
    """
    if host.built_manager_class() is not None:
        return False
    logger.warning("The memory backend could not be built, so no memory is used now (%s)", type(error).__name__)
    return True


async def _for_a_request(backend: Awaitable[Any]) -> Any:
    """What *backend* gives, or ``MemoryReadError`` if it cannot be built."""
    try:
        return await backend
    except Exception as error:
        if not unbuilt(error):
            raise
        raise MemoryReadError("The memory could not be read.") from None


# ── By name ───────────────────────────────────────────────────────────────
# A backend that takes names is bound for each use, and nobody keeps what is bound: every read
# finds the number the memory has now. Without a database of the host there are no numbers, and
# the backend is called as the embedded client calls it.


def _named(manager: MemoryManager, state: Clearing | MemoryState | None, *, write: bool) -> MemoryManager:
    """*manager* for one memory by what the record says, or raise: never the first name for want of the present one."""
    if state is None:
        return manager
    if isinstance(state, MemoryState):
        try:
            return manager.bind(write=state.write if write else None, read=state.read)
        except ValueError:
            pass
    raise MemoryReadError("The memory could not be read.")


# ── In a run ──────────────────────────────────────────────────────────────


def readable(runtime: Any, *, user_id: str, agent_name: str | None) -> tuple[Readable, ...]:
    """Which memories a run may read, the first its own. The one place that says so.

    A run of a synth reads the synth's, whoever writes to it, and in the usual mode what the
    synth has with the person it answers, if nobody else was ever in the conversation: that is
    asked again in the transaction of every read (``person_memory.py``). A person's run, of the
    main chat or a custom agent, reads all the person has with these. So does one that the
    host starts for them, such as a scheduled task's. If somebody else's message starts it,
    or nobody can tell whose, it reads its own memory only: what it says may be read by
    others.
    """
    execution = execution_of(runtime) or host.current_memory_execution()
    if execution is not None:
        own = Readable(OWN, InstanceMemoryName(execution.instance.id))
        if not may_have_persons(execution):
            return (own,)
        return (own, Readable(WITH_PERSON, PersonInstanceMemoryName(execution.requester.subject_id, execution.instance.id)))
    own = PersonMemoryName(user_id, agent_name)
    if reads_others(sender_of_run(runtime)):
        return (Readable(OWN, own), Readable(OTHERS, own))
    return (Readable(OWN, own),)


def may_have_persons(execution: Any) -> bool:
    """Whether it is worth asking if this run may use what its person has with its instance. Called off the loop."""
    from deerflow.agent_instances import person_memory

    return execution is not None and person_memory.asks(execution, get_memory_config().mode) and keeps_with_synths(installation())


def _of_run(runtime: Any, user_id: str, agent_name: str | None) -> MemoryManager:
    """The memory of an instance's run, and for a person's the backend, bound for this run."""
    execution = execution_of(runtime) or host.current_memory_execution()
    if execution is not None:
        from deerflow.agent_instances.memory import get_instance_memory_manager

        return get_instance_memory_manager(execution, installation)
    context = getattr(runtime, "context", None)
    thread, run = (context.get(name) if isinstance(context, dict) else None for name in ("thread_id", "run_id"))
    # Without an account it is nobody's memory, which stands alone.
    reads = readable(runtime, user_id=user_id, agent_name=agent_name) if user_id is not None else ()
    reader = MemoryReader(thread=thread if isinstance(thread, str) else None, reads=reads, changes=_changes(runtime), run=run if isinstance(run, str) else None, asked_at=_asked_at(runtime))
    return bound_for(memory.get_memory_manager(), reader)


def _asked_at(runtime: Any) -> datetime | None:
    state = getattr(runtime, "state", None)
    messages = (state.get("messages") if isinstance(state, dict) else None) or ()
    return next((time for message in reversed(messages) if getattr(message, "type", None) == "human" and (time := accepted_time(message.additional_kwargs.get(ACCEPTED_AT_KEY)))), None)


def _changes(runtime: Any) -> bool:
    """Whether a person's run may change a memory: not if it is a stranger's message that it answers."""
    return sender_of_run(runtime) != SENDER_KIND_STRANGER


def for_run_sync(runtime: Any = None, *, user_id: str, agent_name: str | None = None, write: bool = False) -> MemoryManager:
    """The memory of a run, for its prompt and its tools. Called off the loop.

    Without *runtime*, or with one that names no instance, the run is the one this is called in.
    *user_id* and *agent_name* say whose memory a person's run has. *write* says that the caller
    may change it. If its name cannot be found out, a backend whose failed reads end a run
    raises ``MemoryReadError``, any other ``MemoryManagerError``.
    """
    try:
        manager = _of_run(runtime, user_id, agent_name)
    except AgentDenied:
        raise  # A refusal, though its class makes it an OSError too.
    except (SQLAlchemyError, OSError) as error:
        if (execution_of(runtime) is None and host.current_memory_execution() is None) or not installation_takes_names():
            raise
        logger.warning("An instance's memory is not read now: whether it may be could not be found out (%s)", type(error).__name__)
        config = get_memory_config()
        fatal = host.memory_read_failures_are_fatal(config.manager_class, config.backend_config)
        raise (MemoryReadError if fatal else MemoryManagerError)("The memory could not be read.") from None
    if not takes_names(manager):
        return manager
    state = read_clearing_sync(user_id, agent_name, named=True, write=write)
    try:
        return _named(manager, state, write=write)
    except MemoryReadError as error:
        if manager.read_failures_are_fatal:
            raise
        raise MemoryManagerError(str(error)) from None


class Learning(NamedTuple):
    """The memory a conversation is handed to and what of it goes there, both by one look at the record."""

    manager: MemoryManager
    messages: list[BaseMessage]
    # The whole conversation without what was cleared, if the caller gave it.
    conversation: list[BaseMessage]


def _branched_at(manager: MemoryManager, thread_id: Any) -> datetime | None:
    """When this conversation was made as a branch, for a person's memory in the database."""
    ask = getattr(getattr(manager, "_storage", None), "branched_at", None)
    return ask(thread_id) if callable(ask) and isinstance(thread_id, str) else None


def _memory_of_run(runtime: Any, user_id: str, agent_name: str | None) -> tuple[MemoryManager | None, SynthClearing | None, Callable[[Any], Any]]:
    """The memory a run learns into, and for an instance's what holds for it.

    An instance's memory and its clearing are one row: if it cannot be read, there is no
    memory for this hand-over and the run goes on. A person's clearing is still to be read.
    What a stranger's message started teaches a memory of items nothing. The third is
    for a clearing that is read: it adds what else such a memory does not learn.
    """
    as_read = lambda clearing: clearing  # noqa: E731
    from deerflow.agent_instances.memory import synth_clearing

    try:
        manager = _of_run(runtime, user_id, agent_name)
    except (SQLAlchemyError, OSError) as error:
        if execution_of(runtime) is None:
            raise
        unreadable(error)
        return None, None, as_read
    except Exception as error:  # noqa: BLE001 -- the reply is given: only what would be learned of it is lost
        if not unbuilt(error):
            raise
        return None, None, as_read
    if execution_of(runtime) is None and getattr(manager, "shows_items", False) is True:
        if not _changes(runtime):
            return None, None, as_read
        context = getattr(runtime, "context", None)
        try:
            branched_at = _branched_at(manager, context.get("thread_id") if isinstance(context, dict) else None)
        except (SQLAlchemyError, OSError) as error:
            unreadable(error)
            return None, None, as_read
        return manager, None, lambda clearing: SynthClearing(*(clearing or Clearing(None, under_way=False)), branched_at=branched_at)
    return manager, synth_clearing(manager), as_read


def _own_only(manager: MemoryManager, runtime: Any) -> bool:
    """Whether what this run hands over is learned into its own memory without a look at the person's others, which it did not read either."""
    return execution_of(runtime) is None and getattr(manager, "shows_items", False) is True and not reads_others(sender_of_run(runtime))


def _learning(manager: MemoryManager, clearing: Clearing | MemoryState | SynthClearing | None, messages: Sequence[BaseMessage], conversation: Sequence[BaseMessage] = (), own_only: bool = False) -> Learning | None:
    if takes_names(manager):
        try:
            manager = _named(manager, clearing, write=True)
        except MemoryReadError:
            return None
    going = messages_to_learn(messages, clearing, conversation=conversation)
    whole = messages_to_learn(conversation, clearing) if going else []
    if own_only:
        going, whole = ([message.model_copy(update={"additional_kwargs": {**message.additional_kwargs, OWN_MEMORY_ONLY_KEY: True}}) for message in some] for some in (going, whole))
    return Learning(manager, going, whole)


async def to_learn(runtime: Any, messages: Sequence[BaseMessage], *, user_id: str, agent_name: str | None) -> Learning | None:
    """What a run hands over at its end, and to which memory; ``None``: to none."""
    manager, clearing, as_read = await asyncio.to_thread(_memory_of_run, runtime, user_id, agent_name)
    if manager is None:
        return None
    if clearing is None:
        clearing = as_read(await read_clearing(user_id, agent_name, named=takes_names(manager)))
    return _learning(manager, clearing, messages, (), _own_only(manager, runtime))


def to_learn_sync(
    runtime: Any,
    messages: Sequence[BaseMessage],
    *,
    user_id: str,
    agent_name: str | None,
    conversation: Sequence[BaseMessage] = (),
    clearing_read: Callable[[], Clearing | None] | None = None,
) -> Learning | None:
    """``to_learn`` off the loop, also for a part of a *conversation* that is about to be compacted.

    *clearing_read* gives what was read before for a person's memory; without it, it is read here.
    """
    manager, clearing, as_read = _memory_of_run(runtime, user_id, agent_name)
    if manager is None:
        return None
    if clearing is None:
        clearing = as_read(clearing_read() if clearing_read is not None else read_clearing_sync(user_id, agent_name, named=takes_names(manager)))
    return _learning(manager, clearing, messages, conversation, _own_only(manager, runtime))


# ── A person's memory ─────────────────────────────────────────────────────


def backend_of_people() -> MemoryManager:
    """The backend that keeps people's memories, for whoever clears one or removes an account. Called off the loop.

    To read or to write a memory ask ``of_person``.
    """
    return memory.get_memory_manager()


async def of_person(user_id: str, agent_name: str | None = None, *, write: bool = False) -> MemoryManager:
    """The memory of a person's main chat, or of their custom agent; to be read, and with *write* changed.

    The caller has checked that it acts for this person and that *agent_name* can be one, and
    passes both to each call as well: a backend without names keeps all memories behind one
    manager and chooses by those. Raises ``MemoryReadError`` if the backend cannot be built or
    the name cannot be found out.
    """
    manager = await _for_a_request(asyncio.to_thread(backend_of_people))
    if not takes_names(manager):
        return bound_for(manager, MemoryReader(person=True))
    return _named(manager, await read_clearing(user_id, agent_name, named=True, write=write), write=write)


async def person_names(user_id: str, agent_names: Sequence[str | None]) -> list[PersonMemoryName]:
    """What these memories of a person are called now, each by its own name alone; ``None`` is the main chat's.

    For a backend that takes names, on the loop, by one look at the record, which leaves no
    row. Raises ``MemoryReadError`` if the names cannot be found out.
    """
    state = await read_clearing(user_id, None, named=True)
    if not isinstance(state, MemoryState):
        raise MemoryReadError("The memory could not be read.")
    # The main chat's read has every agent that was ever written to or cleared.
    numbers = {name.agent_name: name.number for name in state.read}
    return [PersonMemoryName(state.write.user_id, agent, numbers.get(agent, 0)) for agent in agent_names]


async def agent_deleted(user_id: str, agent_name: str) -> None:
    """Take out what is kept of a deleted custom agent's memory, once it has a new name. Never raises: the agent is gone."""
    from deerflow.agents.memory.database_storage import people_in_database
    from deerflow.agents.memory.removals import empty_default_copy

    try:
        manager = await asyncio.to_thread(installation)
        if takes_names(manager):
            await take_out_earlier(manager, user_id, agent_name)
        elif await asyncio.to_thread(people_in_database):
            await empty_default_copy(user_id, agent_name)
    except Exception as error:  # noqa: BLE001 -- nobody reads it any more
        logger.warning("Something is left of the memory of a deleted custom agent (%s)", type(error).__name__)


async def remove_names(names: Sequence[MemoryName], *, seconds: float = REMOVAL_SECONDS, announced: int = logging.INFO) -> tuple[MemoryName, ...]:
    """Remove the memories of something that was deleted; return those of which something may be left.

    Called after the deletion was committed, on the loop. Never raises, and nobody waits longer
    than *seconds*: the removal then goes on by itself. The log says before the first call what
    is to go, for a process that ends too early, at the level *announced*, and afterwards what is left. A backend without
    names is asked nothing, and not built for this.
    """
    names = tuple(names)
    if not names:
        return ()
    try:
        if not await names_are_taken():
            return ()
        manager = await asyncio.to_thread(installation)
    except Exception as error:  # noqa: BLE001 -- the deletion stands
        logger.warning("The memory service could not be asked to remove %s (%s)", texts(names), type(error).__name__)
        return names
    return await remove_from(manager, names, seconds=seconds, announced=announced)


# ── What a person has with a persistent instance ──────────────────────────
# It is the person's alone, and exists where people's memories are kept in the database or under names.


def keeps_with_synths(manager: MemoryManager) -> bool:
    """Whether this backend keeps separate memories for pairs of people and synths."""
    return takes_names(manager) or callable(getattr(getattr(manager, "_storage", None), "with_synth", None))


def with_synth_in_run(execution: Any) -> MemoryManager:
    """What the person this run answers has with its instance. Called off the loop.

    Every use of it is admitted anew (``agent_instances/person_memory.py``) and raises
    ``AgentDenied`` where the run may not. ``NotImplementedError`` if there is no such memory.
    """
    from deerflow.agent_instances.memory import get_person_memory_manager

    return get_person_memory_manager(execution, installation)


async def _people_with_synths() -> MemoryManager:
    manager = await _for_a_request(asyncio.to_thread(backend_of_people))
    if not keeps_with_synths(manager):
        raise NotImplementedError("People have no memory with an instance under the configured memory backend")
    return manager


def _record():
    if (sf := open_session_factory()) is None:
        raise MemoryReadError("The memory could not be read.")
    return sf


async def synths_with(user_id: str) -> list[str]:
    """The instances this person has a memory with, also those they have lost access to; none where there is no such memory."""
    if (sf := open_session_factory()) is None:
        return []
    async with sf() as session:
        found = list(await numbers_with(session, user_id))
    try:
        return found and await _people_with_synths() and found
    except NotImplementedError:
        return []


async def with_synth(user_id: str, instance_id: str) -> MemoryManager:
    """What this person has with this instance, to be read by them. The caller has checked that it acts for this person.

    Their access to the instance makes no difference, nor does its owner. ``KeyError`` if there
    is no such instance any more: its memory went with it.
    """
    manager = await _people_with_synths()
    async with _record()() as session:
        number = (await numbers_with(session, user_id, [instance_id]))[instance_id]
    if takes_names(manager):
        return manager.bind(write=None, read=(PersonInstanceMemoryName(make_safe_user_id(user_id), instance_id, number),))
    return manager.with_storage(manager._storage.with_synth(user_id, instance_id, changes=True))


async def clear_with_synth(user_id: str, instance_id: str) -> None:
    """Clear what this person has with this instance, for them; their others stay. Somebody who stops waiting stops no step.

    ``KeyError`` as in ``with_synth``. Under names it is empty from its new name on, and
    ``MemoryNotRemoved`` says that something may be left under an earlier one, which the next
    clearing asks for again.
    """
    manager, sf = await _people_with_synths(), _record()

    def empty(session: Session) -> int:
        if session.get_bind().dialect.name == "sqlite":
            # It holds no single row, so nobody else writes from here on.
            session.execute(text("BEGIN IMMEDIATE"))
        # Held, and no row is made for one that is deleted.
        if user_id not in memory_items.hold_accounts(session, [user_id]) or not memory_items.hold_synth(session, instance_id):
            raise KeyError(instance_id)
        return memory_items.clear_with_synth(session, user_id, instance_id).row.number

    async def both() -> None:
        if not takes_names(manager):
            async with sf() as session:
                if instance_id not in await numbers_with(session, user_id, [instance_id]):
                    raise KeyError(instance_id)
            await asyncio.to_thread(manager.with_storage(manager._storage.with_synth(user_id, instance_id, changes=True)).clear_memory, user_id=user_id)
            return
        async with sf() as session, session.begin():
            number = await session.run_sync(empty)
        names = [PersonInstanceMemoryName(make_safe_user_id(user_id), instance_id, earlier) for earlier in range(number - 1, -1, -1)]
        if left := await remove_from(manager, names, seconds=REMOVAL_SECONDS):
            raise MemoryNotRemoved(left)

    await await_drained(both())


# ── A persistent instance's memory, for its owner ─────────────────────────


async def _require_owner(agents, actor, instance_id: str) -> None:
    """Only the owner reads or changes what an instance remembers. The memory's own admission checks this again under the instance's row lock."""
    # The account lookup borrows this session, and reads only inside a transaction.
    async with agents._sf() as session, session.begin():
        await agents._human(actor, session=session)
        await owner_gate.require_owner(session, instance_id, actor.subject_id, lock=False, directory=agents.directory)


def instance_backend() -> MemoryManager | None:
    """The installation's backend if instances have a memory under it. Called off the loop."""
    from deerflow.agent_instances.memory import instance_memory_backend

    return instance_memory_backend(installation)


def bound(base: MemoryManager, storage: SqlMemoryStorage) -> tuple[MemoryManager, dict[str, str]]:
    """The manager of an admitted instance's memory, and the names each of its calls takes."""
    from deerflow.agent_instances.admitted_memory import AdmittedMemory

    manager = AdmittedMemory.of(storage.service, storage.scope, base) if takes_names(base) else base.with_storage(storage)
    return manager, {"agent_name": storage.scope.agent_name, "user_id": storage.scope.actor.subject_id}


async def _of_owner(agents, actor, instance_id: str, *, write: bool) -> tuple[MemoryManager, SqlMemoryStorage]:
    await _require_owner(agents, actor, instance_id)
    base = await _for_a_request(run_file_io(instance_backend))
    if base is None:
        raise NotImplementedError("The configured memory backend has no qualified instance scope")
    from deerflow.agent_instances.memory import instance_memory_service  # Loaded off the loop by now.

    return base, await instance_memory_service(agents).bind(actor=actor, instance_id=instance_id, management_write=write)


async def of_instance(agents, actor, instance_id: str, *, write: bool = False) -> tuple[MemoryManager, dict[str, str]]:
    """An instance's memory for its owner, and the names each call takes; make the calls through ``ask_instance``.

    Raises ``NotImplementedError`` if instances have no memory under the configured backend,
    and ``MemoryReadError`` if that cannot be built.
    """
    return bound(*await _of_owner(agents, actor, instance_id, write=write))


async def ask_instance(run: Callable[..., Awaitable[Any]], manager: MemoryManager, operation: str, *, write: bool = False, **kwargs: Any) -> Any:
    """Make one call on what ``of_instance`` gave. *run* is ``run_memory_call``.

    Its few threads may wait for the host's loop, so they do the checks. What asks a service
    that can be slow leaves them first, for the pool of all other work.
    """
    from deerflow.agent_instances.admitted_memory import AdmittedMemory

    if not isinstance(manager, AdmittedMemory):
        return await run(getattr(manager, operation), **kwargs)
    return await asyncio.to_thread(await run(manager.admitted_call, operation, write=write), **kwargs)


async def clear_instance(agents, actor, instance_id: str) -> dict[str, Any]:
    """Clear an instance's memory for its owner; return the empty one. Somebody who stops waiting stops no step.

    Where the backend takes names the epoch is raised first, and the memory is empty from then
    on. Then what it holds under every earlier name is removed; ``MemoryNotRemoved`` says that
    something may be left there, and the next clearing asks for all of it again. Raises ``NotImplementedError`` like ``of_instance``.
    """
    base, storage = await _of_owner(agents, actor, instance_id, write=True)
    from deerflow.agent_instances.memory import run_memory_call

    if not takes_names(base):
        manager, scope = bound(base, storage)
        return await await_drained(run_memory_call(manager.clear_memory, **scope))

    async def both() -> dict[str, Any]:
        await run_memory_call(storage.clear_all)
        if left := await remove_from(base, instance_names(instance_id, storage.scope.epoch - 1), seconds=REMOVAL_SECONDS):
            raise MemoryNotRemoved(left)
        return {"facts": []}

    return await await_drained(both())
