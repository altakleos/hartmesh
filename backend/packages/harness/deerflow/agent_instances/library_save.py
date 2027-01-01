"""Save to library: one host save, whoever asks for it.

A participant presses "Save to library", or asks the synth, which calls its tool;
the owner saves from the folder of earlier files. Each is the same operation: a
copy of its own into ``library/``, under a free name, with the record of who
saved it and from where written only once the copy is confirmed. The source
stays as it is, and deleting it later leaves the copy.
"""

import io
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath

from deerflow.agent_instances import upgrade_move
from deerflow.agent_instances.agent_files import AgentFileRefusal
from deerflow.agent_instances.areas import BEFORE_UPGRADE, LIBRARY, place, root_of
from deerflow.agent_instances.library import LibraryFile
from deerflow.persistence.agent_instances.model import SynthLibraryEntryRow
from deerflow.spaces.filesystem import FileTooLarge, UnsafeSpacePath, _path
from deerflow.spaces.service import MAX_TRANSFER_BYTES


@dataclass(frozen=True)
class Saved:
    """A confirmed copy in the library: the name it took, who saved it and when."""

    library_path: str
    saved_by: str
    saved_at: datetime

    def answer(self):
        return {"library_path": self.library_path, "saved_by": self.saved_by, "saved_at": self.saved_at.isoformat()}


def destination(source, library_path=None) -> str:
    """The name asked for in the library: the one given, or the source's own name at its root."""
    name = library_path if library_path is not None else PurePosixPath(source).name
    try:
        relative = _path(name) if isinstance(name, str) and name and not name.startswith("/") else None
    except UnsafeSpacePath:
        relative = None
    if relative is None or relative == "." or any(len(part.encode("utf-8")) > 255 for part in relative.split("/")):
        raise AgentFileRefusal("invalid-name")
    return f"{root_of(LIBRARY)}/{relative}"


async def save(agents, *, instance, requester, operation_id, source, record: LibraryFile, admission, library_path=None, reader=None) -> Saved:
    from deerflow.sandbox.file_material import library_copy

    with library_copy(instance.home_id, source):
        return await _save(agents, instance=instance, requester=requester, operation_id=operation_id, source=source, record=record, admission=admission, library_path=library_path, reader=reader)


async def _save(agents, *, instance, requester, operation_id, source, record: LibraryFile, admission, library_path=None, reader=None) -> Saved:
    """Copy *source*, a path of the Home, into the library for *requester*.

    *admission* is the rule of the place the source lies in, for every transaction
    of the save; *reader* is who reads the source under it (the host by default).
    Only the folder of earlier files gives a whole folder.
    """
    target = destination(source, library_path)
    files = agents.files
    reader = reader or instance.principal
    # Until the earlier files are moved, a folder named library may be an old one.
    await upgrade_move.require_moved(files, instance)
    whole = False
    if place(source) is not None and place(source).kind == BEFORE_UPGRADE:
        try:
            metadata = await files.entry_stat(actor=reader, space_id=instance.home_id, path=source, controller_admission=admission)
        except (FileNotFoundError, NotADirectoryError, PermissionError, UnsafeSpacePath):
            raise AgentFileRefusal("not-found") from None
        whole = stat.S_ISDIR(metadata.st_mode)
    if whole:
        result = await agents.agent_files.apply(instance=instance, requester=requester, operation_id=operation_id, action="copy", source_path=source, path=target, library=record, admission=admission)
    else:
        # A retry under the same operation reads the same bytes, and so names the same request.
        try:
            payload, _ = await files.export_regular(actor=reader, space_id=instance.home_id, path=source, maximum_bytes=MAX_TRANSFER_BYTES, controller_admission=admission)
        except FileTooLarge:
            raise AgentFileRefusal("file-too-large") from None
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError, PermissionError, UnsafeSpacePath):
            raise AgentFileRefusal("not-found") from None
        result = await agents.agent_files.apply(instance=instance, requester=requester, operation_id=operation_id, action="put", path=target, content=io.BytesIO(payload), size=len(payload), library=record, admission=admission)
    relative = result.path.removeprefix(root_of(LIBRARY) + "/")
    async with agents._sf() as session:
        entry = await session.get(SynthLibraryEntryRow, (instance.id, relative))
    if entry is None:
        raise AgentFileRefusal("file-write-failed", file_outcome="unconfirmed")
    return Saved(relative, entry.saved_by, entry.saved_at)
