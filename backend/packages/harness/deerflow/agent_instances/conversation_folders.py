"""A deleted conversation's working folder goes with it.

Deleting a conversation removes its thread at once and keeps its binding as a
tombstone; the folder is removed afterwards by one host file operation. If that
fails, or the Gateway stops first, the maintenance pass removes the folder of
every conversation of a synth whose thread no longer exists. A folder is removed
only for a binding of that synth, never for a name alone, and never while its
thread is reserved, as a branch's is while it is being made.
"""

import logging
from uuid import uuid4

from sqlalchemy import select

from deerflow.agent_instances import upgrade_move
from deerflow.agent_instances.areas import CONVERSATION, root_of
from deerflow.agent_instances.contract import InstanceIdentity
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.spaces.filesystem import UnsafeSpacePath

logger = logging.getLogger(__name__)

READABLE = ("active", "suspended")
PAGE = 500
PAGES_PER_PASS = 20


class _Kept(Exception):
    """The folder stays: its conversation exists again, or something still holds it."""


def _guard(instance, thread_id, *, reserved_by_caller):
    async def admit(session, _rows):
        row = await session.get(AgentInstanceRow, instance.id, with_for_update=True, populate_existing=True)
        binding = await session.get(AgentConversationRow, thread_id)
        if row is None or row.home_id != instance.home_id or binding is None or binding.instance_id != instance.id:
            raise _Kept()
        if await session.get(ThreadMetaRow, thread_id) is not None:
            raise _Kept()
        if not reserved_by_caller:
            held = select(RunRow.run_id).where(RunRow.thread_id == thread_id, RunRow.status.in_(("pending", "running"))).limit(1)
            if await session.scalar(held) is not None:
                raise _Kept()

    return admit


async def remove(files, instance, thread_id, *, reserved_by_caller=False) -> bool:
    """Remove one deleted conversation's folder. True when it is gone, False when it stays for now."""
    if instance.home_id is None or await upgrade_move.record(files, instance.home_id) is None:
        # Until the earlier files are moved, a top-level conversations/ is not the working storage.
        return False
    path = root_of(CONVERSATION, thread_id)
    try:
        await files.entry_stat(actor=instance.principal, space_id=instance.home_id, path=path, controller_admission=None)
    except (FileNotFoundError, NotADirectoryError, UnsafeSpacePath):
        return True
    home = await files.registry.get(actor=instance.principal, space_id=instance.home_id)
    try:
        await files.remove_tree(
            actor=instance.principal,
            space_id=instance.home_id,
            expected_generation=home.generation,
            operation_id=uuid4().hex,
            path=path,
            controller_admission=_guard(instance, thread_id, reserved_by_caller=reserved_by_caller),
            host=True,
        )
    except _Kept:
        return False
    except FileNotFoundError:
        return True
    return True


async def remove_for_thread(agents, thread_id, *, reserved_by_caller=False) -> bool:
    """Remove the folder of a conversation whose thread was just deleted."""
    async with agents._sf() as session:
        binding = await session.get(AgentConversationRow, thread_id)
        row = await session.get(AgentInstanceRow, binding.instance_id) if binding is not None else None
    if row is None or row.status not in READABLE or row.home_id is None:
        return False
    return await remove(agents.files, InstanceIdentity.from_row(row), thread_id, reserved_by_caller=reserved_by_caller)


async def _deleted_among(agents, instance, names):
    """Of these folder names, the conversations of this synth whose thread no longer exists."""
    async with agents._sf() as session:
        return (
            await session.scalars(
                select(AgentConversationRow.thread_id).where(
                    AgentConversationRow.instance_id == instance.id,
                    AgentConversationRow.thread_id.in_(names),
                    ~select(ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id == AgentConversationRow.thread_id).exists(),
                )
            )
        ).all()


async def sweep(agents, resume: dict[str, str] | None = None) -> int:
    """The maintenance pass: remove the folders of conversations whose thread no longer exists.

    A pass reads at most ``PAGES_PER_PASS`` pages of ``PAGE`` folder names of each synth, in name
    order. ``resume`` holds, for each synth's Home, the last name read when a pass stopped before the
    end of its ``conversations/``, so the next pass goes on after it and every folder is reached
    over successive passes; a pass that reaches the end clears it, and the next one starts again.
    """
    resume = {} if resume is None else resume
    removed = 0
    for instance in await upgrade_move.homes(agents):
        files = agents.files
        for _ in range(PAGES_PER_PASS):
            try:
                if await upgrade_move.record(files, instance.home_id) is None:
                    break
                names, more = await files.directory_names(actor=instance.principal, space_id=instance.home_id, path="conversations", after=resume.get(instance.home_id, ""), limit=PAGE)
            except FileNotFoundError:
                resume.pop(instance.home_id, None)
                break
            except Exception as error:
                logger.warning("agents: conversation folders of synth %s were not checked (%s)", instance.id, type(error).__name__)
                break
            if names:
                for thread_id in await _deleted_among(agents, instance, names):
                    try:
                        removed += await remove(files, instance, thread_id)
                    except Exception as error:
                        logger.warning("agents: the folder of a deleted conversation of synth %s stays for now (%s)", instance.id, type(error).__name__)
            if not more:
                resume.pop(instance.home_id, None)
                break
            resume[instance.home_id] = names[-1]
    return removed
