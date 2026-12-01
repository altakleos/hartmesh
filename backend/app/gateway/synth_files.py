"""A person's reads of a synth's files: one place at a time, as that place's rule admits them."""

import os
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from pathlib import PurePosixPath

from fastapi import Request

from app.gateway.refusals import SynthUnavailable
from app.gateway.routers.agent_instances import _service as instance_service
from app.gateway.routers.spaces import SpaceFileResponse, _actor
from deerflow.agent_instances import areas
from deerflow.agent_instances.agent_files import AgentFileRefusal
from deerflow.agent_instances.areas import READ, Area
from deerflow.agent_instances.contract import AgentDenied, ResidentFilesBusy
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.spaces.contract import SpaceDenied, SpaceNotFound
from deerflow.spaces.filesystem import FileConflict, FileTooLarge, UnsafeSpacePath
from deerflow.spaces.service import MAX_TRANSFER_BYTES, SpaceOperationPending
from deerflow.utils.file_io import await_drained, run_file_io


async def authority_of(request: Request):
    service = await instance_service(request)
    authority = getattr(request.app.state, "agent_conversations", None)
    return authority if authority is not None and authority.instances is service else AgentConversations(service)


async def open_area(request: Request, instance_id, kind, key=None) -> Area:
    """The place a route names, for the person who asks; nothing of the rule is decided here alone."""
    authority = await authority_of(request)
    actor = await _actor(request)
    try:
        if kind == areas.CONVERSATION:
            return await areas.conversation_area(authority, actor=actor, instance_id=instance_id, thread_id=key)
        return await areas.synth_area(authority, actor=actor, instance_id=instance_id, kind=kind, key=key)
    except (AgentDenied, SpaceDenied):
        raise SynthUnavailable() from None


@contextmanager
def as_unavailable():
    """A person whose access ended while they asked gets the answer of an unknown synth."""
    try:
        yield
    except (AgentDenied, SpaceNotFound):
        raise SynthUnavailable() from None


@contextmanager
def _reading(area: Area, path, *, root=False):
    """The answers to a person's read in a place, whatever refuses it."""
    try:
        yield area.inside(path, root=root)
    except (FileNotFoundError, UnsafeSpacePath):
        raise AgentFileRefusal("not-found") from None
    except (AgentDenied, SpaceNotFound):
        raise SynthUnavailable() from None
    except PermissionError:
        raise AgentFileRefusal("not-found") from None
    except FileTooLarge:
        raise AgentFileRefusal("file-too-large") from None
    except FileConflict:
        raise AgentFileRefusal("file-changed") from None
    except SpaceOperationPending as exc:
        raise ResidentFilesBusy(area.instance.name, cause=exc.cause) from None


async def list_area(area: Area, path, limit):
    """One folder of a place. A place nothing was put in yet is an empty one."""
    with _reading(area, path, root=True) as target:
        try:
            entries, truncated = await area.files.list_directory(actor=area.reader, space_id=area.instance.home_id, path=target, limit=limit, follow_symlinks=False, controller_admission=area.admission())
        except FileNotFoundError:
            if path:
                raise
            return [], False
    return [{**asdict(entry), "path": area.relative(entry.path)} for entry in entries], truncated


async def read_area(area: Area, path, *, max_bytes=MAX_TRANSFER_BYTES):
    """The whole of one regular file of a place, or its size and time alone with ``max_bytes=None``."""
    with _reading(area, path) as target:
        limit = None if max_bytes is None else min(max_bytes, MAX_TRANSFER_BYTES)
        return await area.files.export_regular(actor=area.reader, space_id=area.instance.home_id, path=target, maximum_bytes=limit, controller_admission=area.admission())


async def stat_area(area: Area, path):
    with _reading(area, path) as target:
        return await area.files.entry_stat(actor=area.reader, space_id=area.instance.home_id, path=target, controller_admission=area.admission())


@asynccontextmanager
async def pinned_file(area: Area, path):
    """One regular file of a place, held open: what is read of it later is this file, whatever happens to its name."""
    from deerflow.files.store import DescriptorSource

    home, descriptors = area.instance.home_id, []

    def pin(volume, target):
        with volume.filesystem() as filesystem:
            descriptors.append(filesystem.open_regular(target, follow_symlinks=False))

    try:
        with _reading(area, path) as target:
            async with area.files.registry.admitted(actor=area.reader, requests={home: (READ, area.home_generation)}) as (session, rows):
                volume = await area.files._volume(session, rows[home][0])
                await area.admission()(session, rows)
                await await_drained(run_file_io(pin, volume, target))
        yield DescriptorSource(descriptors[0], PurePosixPath(path).name)
    finally:
        for descriptor in descriptors:
            os.close(descriptor)


class AreaFileResponse(SpaceFileResponse):
    """One file of a place, streamed. No link is followed, so nothing leads out of the place."""

    def __init__(self, area: Area, path, download):
        try:
            target = area.inside(path)
        except UnsafeSpacePath:
            raise AgentFileRefusal("not-found") from None
        super().__init__(area.files, area.reader, area.instance.home_id, target, download)
        self._rule = area.admission()

    def _open_descriptor(self):
        try:
            return self._filesystem.open_regular(str(self.path), follow_symlinks=False)
        except (FileNotFoundError, PermissionError, UnsafeSpacePath):
            raise AgentFileRefusal("not-found") from None

    async def _admit_source(self, session, rows):
        await self._rule(session, rows)

    async def _prepare_owned(self):
        try:
            await super()._prepare_owned()
        except (AgentDenied, SpaceNotFound):
            raise SynthUnavailable() from None
