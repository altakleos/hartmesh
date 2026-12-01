"""Branch conversation in a conversation with a synth.

A participant gets a new conversation with the same synth, in which they are the
only participant. It starts with the messages up to the chosen reply, each with
its writer's stamp, and with its own copy of the source's whole working folder.
Every path into the source's folder that the copied state holds is rewritten to
the branch's folder, so nothing in the branch points into another conversation.
"""

import logging
import re
from dataclasses import dataclass
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel

from app.gateway.agent_conversations import _authority, inspection_for_read
from app.gateway.refusals import SynthUnavailable
from app.gateway.routers.spaces import _actor
from deerflow.agent_instances import areas, upgrade_move
from deerflow.agent_instances.agent_files import AgentFileRefusal
from deerflow.agent_instances.contract import AgentDenied, Refusal, ResidentFilesFull
from deerflow.agent_instances.resident_preparation import require_free_room
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow
from deerflow.spaces.filesystem import FileConflict, SpaceFull, UnsafeSpacePath
from deerflow.spaces.service import SpaceOperationPending

logger = logging.getLogger(__name__)

WORKSPACE_CLONE_MODE = "synth_working_folder"
_KIND_REFUSALS = {
    "telegram": lambda binding: Refusal("This conversation is held through Telegram, so nobody can be added to it.", reason="telegram-conversation"),
    "assignment": lambda binding: Refusal("This conversation belongs to an assignment. Use the assignment's actions on the Assignments tab instead.", reason="assignment-conversation", work_id=binding.work_id),
}


def kind_refusal(binding):
    """The gate's answer for a conversation of a kind that is never branched, or None."""
    refuse = _KIND_REFUSALS.get(binding.kind) if binding.kind != "conversation" else None
    return refuse(binding) if refuse is not None else None


class Rewrite:
    """Every occurrence of the source's folder, in every string and every mapping key, names the branch's."""

    def __init__(self, source, target):
        self.old = f"{areas.HOME_ROOT}/conversations/{source}"
        self.new = f"{areas.HOME_ROOT}/conversations/{target}"
        # The folder's path, followed by a slash, by the end, or by anything a thread id cannot hold.
        self._pattern = re.compile(re.escape(self.old) + r"(?![A-Za-z0-9_-])")

    def text(self, value: str) -> str:
        return self._pattern.sub(self.new, value) if self.old in value else value

    def __call__(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self(key): self(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self(item) for item in value)
        if isinstance(value, BaseModel):
            dumped = value.model_dump()
            changed = self(dumped)
            if changed == dumped:
                return value
            return type(value).model_validate(changed)
        return value


@dataclass
class SynthBranchSource:
    """A conversation with a synth that the caller may branch now."""

    authority: object
    actor: object
    instance: object
    thread_id: str

    @property
    def files(self):
        return self.authority.instances.files

    async def create(self, target, *, metadata, display_name):
        """The branch's binding, thread row and its one participant, in one transaction.

        Under the source thread's row lock and the synth's, the caller must still be in
        the source, and the source a conversation of this synth.
        """
        try:
            await self.authority.create(actor=self.actor, instance_id=self.instance.id, thread_id=target, metadata=metadata, display_name=display_name, source_thread_id=self.thread_id, kind="conversation")
        except AgentDenied:
            async with self.authority._sf() as session:
                binding = await session.get(AgentConversationRow, self.thread_id)
            refusal = kind_refusal(binding) if binding is not None else None
            if refusal is not None:
                raise refusal from None
            raise SynthUnavailable() from None

    def _guard(self, target):
        """The check made under the synth's row lock, just before the copy.

        The caller's place in the source was decided when the branch was created; a person
        removed from it since, or whose access has ended, gets no copy of its files.
        """

        async def admit(session, _rows):
            row = await session.get(AgentInstanceRow, self.instance.id, with_for_update=True, populate_existing=True)
            for thread in (self.thread_id, target):
                binding = await session.get(AgentConversationRow, thread)
                if binding is None or binding.instance_id != self.instance.id:
                    raise SynthUnavailable()
            if row is None or row.home_id != self.instance.home_id or row.status != "active":
                raise SynthUnavailable()
            if not await self.authority.locked_permission(session, self.thread_id, self.actor.subject_id):
                raise SynthUnavailable()

        return admit

    async def _full(self):
        return await areas.files_full(self.authority._sf, self.instance, self.actor.subject_id, AgentFileRefusal("files-full", name=self.instance.name))

    async def copy(self, target) -> bool:
        """Copy the source's working folder to the branch's, as one host file operation.

        False when the source has no folder yet; the branch then gets one as any conversation does.
        """
        source, destination = areas.root_of(areas.CONVERSATION, self.thread_id), areas.root_of(areas.CONVERSATION, target)
        principal, home_id = self.instance.principal, self.instance.home_id
        try:
            await self.files.entry_stat(actor=principal, space_id=home_id, path=source, controller_admission=None)
        except (FileNotFoundError, NotADirectoryError, UnsafeSpacePath):
            return False
        try:
            await require_free_room(self.files, self.instance, self.actor.subject_id)
        except ResidentFilesFull:
            raise await self._full() from None
        home = await self.files.registry.get(actor=principal, space_id=home_id)
        try:
            await self.files.copy_tree(
                actor=principal,
                space_id=home_id,
                expected_generation=home.generation,
                operation_id=uuid4().hex,
                source_path=source,
                path=destination,
                on_behalf_of=self.actor.subject_id,
                controller_admission=self._guard(target),
            )
        except SpaceFull:
            raise await self._full() from None
        except (FileConflict, SpaceOperationPending) as error:
            # The source's folder changed during the copy; the person can branch again.
            logger.warning("A branch of synth %s was not made: its source changed during the copy (%s)", self.instance.id, type(error).__name__)
            raise HTTPException(status_code=500, detail="Failed to create branch") from None
        return True


async def admit_branch(request, thread_id) -> SynthBranchSource | None:
    """The gate of "Branch conversation" on a synth's thread; None for a thread no synth has.

    The read rule comes first, so a person who is not in the conversation learns nothing else.
    """
    inspection = await inspection_for_read(request, thread_id)
    if inspection is None:
        return None
    authority = _authority(request)
    async with authority._sf() as session:
        binding = await session.get(AgentConversationRow, thread_id)
        row = await session.get(AgentInstanceRow, inspection.instance.id)
        if binding is None or row is None:
            raise SynthUnavailable()
        if row.status != "active":
            raise await areas.paused(session, row)
    refusal = kind_refusal(binding)
    if refusal is not None:
        raise refusal
    # Until the earlier files are moved, conversations/ may be an old folder.
    await upgrade_move.require_moved(authority.instances.files, inspection.instance)
    return SynthBranchSource(authority, await _actor(request), inspection.instance, thread_id)
