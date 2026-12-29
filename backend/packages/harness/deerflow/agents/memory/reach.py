"""The one place where the host gets a memory for whoever uses it.

A caller says whose memory it wants and gets a manager for it: a run (``for_run_sync``), a
hand-over of a conversation (``to_learn``), whoever acts for a person (``of_person``) and the
owner of a persistent instance (``of_instance``). A search of several memories, which decides
itself who may ask, takes its parts from here (``agent_instances/memory_search.py``).

Only what concerns the backend itself, not one memory in it, asks ``get_memory_manager``
directly: starting and stopping it and cancelling what waits in it. So do the embedded
client and ``scripts/load_memory_sample.py``, which have no host around them.
``tests/test_one_way_to_a_memory.py`` fails for anybody else in the Gateway and the harness.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple

from langchain_core.messages import BaseMessage
from sqlalchemy.exc import SQLAlchemyError

from deerflow.agent_instances import owner_gate
from deerflow.agent_instances.conversations import execution_of
from deerflow.agents import memory
from deerflow.agents.memory import manager as host
from deerflow.agents.memory.clearings import messages_to_learn, read_clearing, read_clearing_sync, unreadable
from deerflow.agents.memory.manager import MemoryManager
from deerflow.persistence.memory_clearings import Clearing
from deerflow.utils.file_io import await_drained, run_file_io

if TYPE_CHECKING:
    from deerflow.agent_instances.memory import SqlMemoryStorage

# ``agent_instances.memory`` is imported where it is used: it brings the default backend with it,
# and that reads files, while this module may be imported first on the event loop.


def installation() -> MemoryManager:
    """The backend the installation uses, never the memory of a run this is called in. Called off the loop."""
    return host._get_host_memory_manager()


def manages_one_agent(manager: MemoryManager) -> bool:
    """Whether one custom agent's memory can be read and changed by itself in this backend."""
    return getattr(manager, "supports_agent_scoped_management", False) is True


# ── In a run ──────────────────────────────────────────────────────────────


def for_run_sync(runtime: Any = None, *, write: bool = False) -> MemoryManager:
    """The memory of a run, for its prompt and its tools. Called off the loop.

    Without *runtime*, or with one that names no instance, the run is the one this is called in.
    *write* says that the caller may change the memory; no backend asks for that yet.
    """
    execution = execution_of(runtime)
    if execution is not None:
        from deerflow.agent_instances.memory import get_instance_memory_manager

        return get_instance_memory_manager(execution, installation)
    return memory.get_memory_manager()


class Learning(NamedTuple):
    """The memory a conversation is handed to and what of it goes there, both by one look at the record."""

    manager: MemoryManager
    messages: list[BaseMessage]
    # The whole conversation without what was cleared, if the caller gave it.
    conversation: list[BaseMessage]


def _memory_of_run(runtime: Any) -> tuple[MemoryManager | None, Clearing | None]:
    """The memory a run learns into, and for an instance's what holds for it.

    An instance's memory and its clearing are one row: if it cannot be read, there is no
    memory for this hand-over and the run goes on. A person's clearing is still to be read.
    """
    from deerflow.agent_instances.memory import synth_clearing

    try:
        manager = for_run_sync(runtime, write=True)
    except (SQLAlchemyError, OSError) as error:
        if execution_of(runtime) is None:
            raise
        unreadable(error)
        return None, None
    return manager, synth_clearing(manager)


async def to_learn(runtime: Any, messages: Sequence[BaseMessage], *, user_id: str, agent_name: str | None) -> Learning | None:
    """What a run hands over at its end, and to which memory; ``None``: to none."""
    manager, clearing = await asyncio.to_thread(_memory_of_run, runtime)
    if manager is None:
        return None
    if clearing is None:
        clearing = await read_clearing(user_id, agent_name)
    return Learning(manager, messages_to_learn(messages, clearing), [])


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
    manager, clearing = _memory_of_run(runtime)
    if manager is None:
        return None
    if clearing is None:
        clearing = clearing_read() if clearing_read is not None else read_clearing_sync(user_id, agent_name)
    going = messages_to_learn(messages, clearing, conversation=conversation)
    return Learning(manager, going, messages_to_learn(conversation, clearing) if going else [])


# ── A person's memory ─────────────────────────────────────────────────────


def of_person_sync(user_id: str, agent_name: str | None = None, *, write: bool = False) -> MemoryManager:
    """The memory of a person's main chat, or of their custom agent. Called off the loop.

    The caller has checked that it acts for this person, and passes both names to each call as
    well: the backends of today keep all memories behind one manager and choose by those.
    """
    return memory.get_memory_manager()


async def of_person(user_id: str, agent_name: str | None = None, *, write: bool = False) -> MemoryManager:
    return await asyncio.to_thread(of_person_sync, user_id, agent_name, write=write)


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
    return base.with_storage(storage), {"agent_name": storage.scope.agent_name, "user_id": storage.scope.actor.subject_id}


async def of_instance(agents, actor, instance_id: str, *, write: bool = False) -> tuple[MemoryManager, dict[str, str]]:
    """An instance's memory for its owner, and the names each call takes; make the calls through ``run_memory_call``.

    Raises ``NotImplementedError`` if instances have no memory under the configured backend.
    """
    await _require_owner(agents, actor, instance_id)
    base = await run_file_io(instance_backend)
    if base is None:
        raise NotImplementedError("The configured memory backend has no qualified instance scope")
    from deerflow.agent_instances.memory import instance_memory_service  # Loaded off the loop by now.

    return bound(base, await instance_memory_service(agents).bind(actor=actor, instance_id=instance_id, management_write=write))


async def clear_instance_summaries(agents, actor, instance_id: str) -> None:
    """Remove the summaries an earlier assistant kept of its owner. They are in the host's row, whatever the backend."""
    from deerflow.agent_instances.memory import instance_memory_service, run_memory_call

    await _require_owner(agents, actor, instance_id)
    storage = await instance_memory_service(agents).bind(actor=actor, instance_id=instance_id, management_write=True)
    await await_drained(run_memory_call(storage.clear_summaries))
