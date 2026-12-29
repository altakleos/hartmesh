"""Take content out of where it is kept once nobody reads it any more.

For a backend that keeps each memory under a name (``takes_names``). A clearing gives a
memory a new name first, so nothing here decides what is read: what could not be removed
is asked for again by the next clearing, or by the next try of an account's removal.
"""

from __future__ import annotations

import asyncio
import atexit
import logging
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from deerflow.agents.memory.manager import MemoryManager, MemoryName, MemoryNotRemoved, resolve_deermem_storage_path
from deerflow.agents.memory.names import memory_text
from deerflow.config.memory_config import get_memory_config
from deerflow.utils.file_io import run_file_io

logger = logging.getLogger(__name__)

# How long somebody waits for a removal. It goes on afterwards.
REMOVAL_SECONDS = 30.0
# Threads of their own, so that a service that does not answer keeps no other work waiting.
_REMOVALS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="memory-removal")
atexit.register(partial(_REMOVALS.shutdown, wait=False, cancel_futures=True))


def takes_names(manager: object) -> bool:
    """Whether this backend keeps each memory under a name the host gives it."""
    return class_takes_names(type(manager))


def class_takes_names(kind: type) -> bool:
    return bool(getattr(kind, "takes_names", bool)())


def texts(names: Sequence[MemoryName]) -> str:
    """The names as they stand in the service, for the log: somebody may have to look there by hand."""
    return ", ".join(memory_text(name) for name in names)


async def _within(seconds: float, asked: asyncio.Future[None]) -> bool:
    """Whether what was *asked* of a thread was done in time. Nobody who stops waiting stops it."""
    done, _ = await asyncio.wait({asked}, timeout=seconds)
    if not done:
        # Its error, if one comes, has nobody left to go to.
        asked.add_done_callback(lambda late: late.cancelled() or late.exception())
        return False
    asked.result()
    return True


async def remove_from(manager: MemoryManager, names: Sequence[MemoryName], *, seconds: float = REMOVAL_SECONDS, announced: int = logging.INFO) -> tuple[MemoryName, ...]:
    """Remove everything under these names; return those of which something may be left, and log them. Never raises.

    *announced* is the level at which the log says before the first call what is to go.
    """
    names = tuple(names)
    if not names:
        return ()
    # Said first, for a process that ends before it can say what is left.
    logger.log(announced, "To be removed from the memory service: %s", texts(names))
    try:
        left, why = (), "it did not answer in time"
        if not await _within(seconds, asyncio.get_running_loop().run_in_executor(_REMOVALS, manager.remove, names)):
            left = names
    except MemoryNotRemoved as error:
        left, why = error.names, "it refused"
    except Exception as error:  # noqa: BLE001 -- whatever went wrong, it is not known to be gone
        left, why = names, type(error).__name__
    if left:
        logger.warning("The memory service may still hold what was to be removed (%s): %s", why, texts(left))
    return left


def _empty_default_copy(user_id: str, agent_name: str | None) -> None:
    from deerflow.agents.memory import database_storage, memory_files
    from deerflow.agents.memory.backends.deermem.deermem.config import DeerMemConfig
    from deerflow.agents.memory.backends.deermem.deermem.core.paths import memory_file_path, retrieval_index_directory
    from deerflow.agents.memory.backends.deermem.deermem.core.retrieval import forget_user
    from deerflow.agents.memory.backends.deermem.deermem.core.storage import FileMemoryStorage
    from deerflow.agents.memory.backends.deermem.deermem.core.updater import MemoryUpdater

    memory_config = get_memory_config()
    settings = memory_config.backend_config or {}
    root = resolve_deermem_storage_path(settings)
    config = DeerMemConfig(storage_path=root, retrieval_adapter="")
    memory = memory_file_path(config, user_id=user_id)
    if database_storage.people_in_database():
        memory_files.remove(memory_files.file_settings(memory_config), user_id, agent_name)
    elif _holds_something(memory, agent_name):
        updater = MemoryUpdater(config, FileMemoryStorage(config))
        if agent_name is None:
            updater.clear_all_memory_data(user_id=user_id)
        else:
            updater.clear_memory_data(agent_name, user_id=user_id)
    index = retrieval_index_directory(root, settings.get("retrieval_index_path"))
    if index is not None:
        forget_user(index, user_id, agent_name)


def _holds_something(memory: Path, agent_name: str | None) -> bool:
    """Whether the default backend ever kept a memory there. Clearing where it did not would make its files."""
    if memory.exists() or (memory.parent / ".memory.journal.json").exists():
        return True
    agents = memory.parent / "agents"
    return any(path.exists() for agent in ([agents / agent_name] if agent_name else agents.glob("*")) for path in (agent / "facts", agent / memory.name))


async def empty_default_copy(user_id: str, agent_name: str | None = None, *, seconds: float = REMOVAL_SECONDS) -> bool:
    """Empty what the default backend keeps of a person's memory while another one is in use.

    Otherwise a change of the backend would bring back what was cleared. The files
    are those the present settings lead to; that backend is not started. Without *agent_name*, the whole memory. Never raises.
    """
    agent = agent_name.lower() if agent_name else None
    try:
        # File work, so it waits for no removal that hangs.
        return await _within(seconds, asyncio.ensure_future(run_file_io(_empty_default_copy, user_id, agent)))
    except Exception as error:  # noqa: BLE001 -- the caller says that the clearing failed
        logger.warning("The default memory backend's copy of a cleared memory could not be emptied (%s)", type(error).__name__)
        return False
