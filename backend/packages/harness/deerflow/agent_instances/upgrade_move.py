"""Move each Home's earlier files into the folder only the synth's owner opens.

Before a conversation had a folder of its own, everything a synth held lay
together at the root of its Home, and nothing recorded which conversation or
person a file came from. So the host moves every entry of the root, whatever its
name, into ``before-upgrade`` and only then makes the library, the conversations
and the assignments. Until that is done no run starts and no person reaches a
file of the synth.

Every target is written down before the first rename. The renames are receipted
file operations of the host, they never replace anything and never follow a
link, and what is still to do is read from the record and from the folder
itself, so the move carries on after an interruption at any point.
"""

import errno
import os
import stat
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import select

from deerflow.agent_instances.contract import InstanceIdentity, ResidentFilesBusy
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.spaces import upgrade_record
from deerflow.spaces.attachments import SpaceAttachments
from deerflow.spaces.backings import BackingUnavailable
from deerflow.spaces.file_import import numbered_paths
from deerflow.spaces.filesystem import FileConflict, SpaceFull, UnsafeSpacePath, _path
from deerflow.spaces.service import SpaceOperationPending
from deerflow.spaces.trees import remove_if_empty
from deerflow.spaces.workflows import acquire, close
from deerflow.utils.file_io import await_drained, run_file_io

OPEN, UNVERIFIED, FULL, FILE_CHANGE, OPERATION, HELD = "open", "unverified", "full", "file-change", "operation", "held"
WAITS = {
    OPEN: "its workspace is still open",
    UNVERIFIED: "its space is unverified",
    HELD: "another operation holds its files; the move goes on when it ends",
    FULL: "its space is full; grow it with si resize --kind synth <GiB>",
    FILE_CHANGE: "a file change is pending; its owner accepts it on the synth's Files tab, or run ai settle",
    OPERATION: "an operation that is not a file change is pending; only ai settle settles it",
}
_READABLE = ("active", "suspended")
FILE_CHANGES = frozenset(("put", "write", "mkdir", "rename", "remove", "copy"))


def is_file_change(request) -> bool:
    return isinstance(request, dict) and request.get("action") in FILE_CHANGES


class _Waits(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class Outcome:
    """What one pass did for one Home: nothing to do, moved, or waiting."""

    entries: int | None = None
    waits: str | None = None
    finished: bool = False


# What a finished move leaves to read


async def _volume(files, home_id):
    async with files.registry._sf() as session:
        row = await session.get(SpaceRow, home_id)
        if row is None:
            raise BackingUnavailable("The Home is unavailable")
        return await files._volume(session, row)


def _read(volume):
    with volume.filesystem() as filesystem:
        return upgrade_record.read(filesystem)


async def record(files, home_id):
    """The Home's record once its move is complete, or None. What is complete stays so and is kept in memory."""
    known = files.moved_homes.get(home_id)
    if known is not None:
        return known
    try:
        found = await await_drained(run_file_io(_read, await _volume(files, home_id)))
    except upgrade_record.RecordUnreadable:
        return None
    if found is None or found["phase"] != upgrade_record.COMPLETE:
        return None
    files.moved_homes[home_id] = found
    return found


async def unfinished(files, home_id):
    """What an unfinished move has recorded so far: ``{}`` without a record, None once it is complete.

    A Home nobody can read now is taken for an unfinished one, which shows less.
    """
    try:
        if await record(files, home_id) is not None:
            return None
        return await await_drained(run_file_io(_read, await _volume(files, home_id))) or {}
    except (BackingUnavailable, OSError):
        return {}


async def require_moved(files, instance):
    """Refuse whatever reads or changes a synth's files until its earlier files are moved."""
    found = await record(files, instance.home_id)
    if found is None:
        raise ResidentFilesBusy(instance.name)
    return found


def _holds(volume):
    """``None`` without the folder of earlier files; otherwise whether anything is in it."""
    with volume.filesystem() as filesystem:
        try:
            descriptor = filesystem.open_directory(upgrade_record.BEFORE_UPGRADE)
        except (FileNotFoundError, UnsafeSpacePath):
            return None
        try:
            with os.scandir(descriptor) as entries:
                return any(True for _ in entries)
        finally:
            os.close(descriptor)


async def _earlier(files, home_id):
    if home_id in files.emptied_homes:
        return None
    found = await record(files, home_id)
    if found is None:
        return None
    holds = await await_drained(run_file_io(_holds, await _volume(files, home_id))) if found["entries"] else None
    if holds is None:
        # Nothing ever adds to the folder, so it does not come back.
        files.emptied_homes.add(home_id)
    return holds


async def has_earlier_files(files, home_id) -> bool:
    """Whether the folder of earlier files still holds something."""
    return bool(await _earlier(files, home_id))


# The move


def _names(filesystem):
    descriptor = filesystem._open("", os.O_RDONLY | os.O_DIRECTORY, allow_root=True, follow_symlinks=False)
    try:
        return sorted(os.listdir(descriptor))
    finally:
        os.close(descriptor)


def _kind(filesystem, path):
    """``None`` for an absent name; otherwise whether it is a folder. A link is neither followed nor a folder."""
    try:
        descriptor = filesystem._open(path, os.O_PATH | os.O_NOFOLLOW, follow_symlinks=False)
    except FileNotFoundError:
        return None
    try:
        return "folder" if stat.S_ISDIR(os.fstat(descriptor).st_mode) else "other"
    finally:
        os.close(descriptor)


def _representable(filesystem):
    """Give each entry whose name is not text a name that is, so that the record can hold it.

    One rename within the root and without replacing, so it is the old name or the new one.
    """
    names = _names(filesystem)
    taken = set(names)
    root = None
    for name in names:
        try:
            _path(name)
            continue
        except UnsafeSpacePath:
            pass
        shown = os.fsencode(name).decode("utf-8", errors="replace")
        while len(shown.encode("utf-8")) > 200:
            shown = shown[:-1]
        free = next((candidate for candidate in numbered_paths(shown) if candidate not in taken), None)
        if free is None:
            raise FileConflict("Destination already exists")
        root = root if root is not None else filesystem._open("", os.O_RDONLY | os.O_DIRECTORY, allow_root=True, follow_symlinks=False)
        try:
            filesystem.move_node(root, name, root, free)
        except BaseException:
            os.close(root)
            raise
        taken.add(free)
    if root is not None:
        try:
            os.fsync(root)
        finally:
            os.close(root)


def _to_move(filesystem, known=()):
    ours = {upgrade_record.MACHINERY, *known, *([upgrade_record.staging(known)] if known else [])}
    return [name for name in _names(filesystem) if name not in ours]


def _no_room(error) -> bool:
    while error is not None:
        if isinstance(error, SpaceFull) or (isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EDQUOT)):
            return True
        error = error.__cause__
    return False


class HomeMove:
    """One Home's move. ``step`` is told of each step before it is taken; a test stops the host there."""

    def __init__(self, agents, instance, step=lambda name: None):
        self.agents, self.files, self.instance, self.step = agents, agents.files, instance, step

    async def _guard(self, session, rows):
        """The Home is this synth's, the synth still has it, and no workspace could be writing to it."""
        row = await session.get(AgentInstanceRow, self.instance.id, with_for_update=True, populate_existing=True)
        if row is None or row.home_id != self.instance.home_id or row.status not in _READABLE:
            raise _Waits(None)
        if await SpaceAttachments._current(session, [self.instance.home_id], lock=True):
            raise _Waits(OPEN)

    async def _admit(self, session, rows):
        home = rows.get(self.instance.home_id)
        if home is None:
            raise _Waits(UNVERIFIED)
        pending = (await session.scalars(select(SpaceFileOperationRow.request).where(SpaceFileOperationRow.space_id == self.instance.home_id, SpaceFileOperationRow.phase == "pending"))).all()
        if pending:
            raise _Waits(FILE_CHANGE if all(is_file_change(request) for request in pending) else OPERATION)
        await self._guard(session, rows)

    async def _held(self, call):
        """One host step on the private area, with everything that could touch the Home kept out."""

        async def perform():
            async with self.files.registry.host_locked([self.instance.home_id]) as (session, rows):
                await self._admit(session, rows)
                row = rows[self.instance.home_id]
                try:
                    volume = await self.files._volume(session, row)
                    descriptors = await run_file_io(acquire, {row.id: volume})
                except BackingUnavailable:
                    raise _Waits(UNVERIFIED) from None
                except SpaceOperationPending:
                    raise _Waits(HELD) from None
                try:
                    return await run_file_io(self.files._io, volume, call)
                finally:
                    await run_file_io(close, descriptors)

        return await await_drained(perform())

    async def _change(self, action, **names):
        async with self.files.registry._sf() as session:
            generation = (await session.get(SpaceRow, self.instance.home_id)).generation
        await getattr(self.files, action)(actor=self.instance.principal, space_id=self.instance.home_id, expected_generation=generation, operation_id=uuid4().hex, controller_admission=self._guard, host=True, **names)

    async def _look(self, call):
        return await self._held(call)

    async def run(self) -> Outcome:
        try:
            return await self._run()
        except _Waits as waits:
            return Outcome(waits=waits.reason)
        except SpaceFull:
            return Outcome(waits=FULL)
        except (BackingUnavailable, upgrade_record.RecordUnreadable):
            return Outcome(waits=UNVERIFIED)
        except SpaceOperationPending as exc:
            # A step whose outcome nobody confirmed is settled from its receipt by the next pass.
            return Outcome(waits=FULL if _no_room(exc) else FILE_CHANGE)
        except OSError as exc:
            if _no_room(exc):
                return Outcome(waits=FULL)
            raise

    async def _run(self) -> Outcome:
        found = await self._look(upgrade_record.read)
        if found is None:
            found = await self._begin()
        if found["phase"] == upgrade_record.MOVING:
            found = await self._gather(found)
        if found["phase"] == upgrade_record.PLACING:
            found = await self._place(found)
            self.files.moved_homes[self.instance.home_id] = found
            return Outcome(entries=len(found["entries"]), finished=True)
        self.files.moved_homes[self.instance.home_id] = found
        return Outcome(finished=True)

    async def _write(self, record, *, first=False):
        self.step("record " + record["phase"])
        await self._held(lambda filesystem: upgrade_record.write(filesystem, record, first=first))
        self.step("recorded " + record["phase"])
        return record

    async def _begin(self):
        self.step("names")
        await self._held(_representable)
        entries = await self._look(_to_move)
        return await self._write(upgrade_record.new(entries, phase=upgrade_record.MOVING if entries else upgrade_record.PLACING), first=True)

    async def _gather(self, found):
        while True:
            entries, folder = found["entries"], upgrade_record.staging(found["entries"])
            # Nothing writes to the Home meanwhile. Were there ever a name the record
            # lacks, it is recorded before it is moved, and never left at the root.
            more = await self._look(lambda filesystem: _to_move(filesystem, entries))
            if not more:
                break
            if await self._look(lambda filesystem: _kind(filesystem, folder)) is None:
                found = await self._write({**found, "entries": [*entries, *more], "landed": upgrade_record.landed([*entries, *more])})
                continue
            raise upgrade_record.RecordUnreadable(errno.EEXIST, "The Home changed while its files were moved")
        if await self._look(lambda filesystem: _kind(filesystem, folder)) is None:
            self.step("staging folder")
            await self._change("mkdir", path=folder)
        for name in entries:
            if await self._look(lambda filesystem, name=name: _kind(filesystem, name)) is None:
                continue
            self.step("move " + name)
            await self._change("rename", path=name, destination=f"{folder}/{name}")
        return await self._write({**found, "phase": upgrade_record.PLACING})

    async def _place(self, found):
        folder = upgrade_record.staging(found["entries"])
        if found["entries"] and await self._look(lambda filesystem: _kind(filesystem, folder)) is not None:
            self.step("place")
            await self._change("rename", path=folder, destination=upgrade_record.BEFORE_UPGRADE)
        for name in upgrade_record.FOLDERS:
            kind = await self._look(lambda filesystem, name=name: _kind(filesystem, name))
            if kind is None:
                self.step("folder " + name)
                await self._change("mkdir", path=name)
            elif kind != "folder":
                raise upgrade_record.RecordUnreadable(errno.EEXIST, "The Home changed while its files were moved")
        return await self._write({**found, "phase": upgrade_record.COMPLETE, "completed_at": upgrade_record.now()})


def is_own_step(request, record) -> bool:
    """Whether a pending change of a Home with this unfinished record is one of the move's own steps."""
    if not record or not isinstance(request, dict):
        return False
    folder, path, target = upgrade_record.staging(record["entries"]), request.get("path"), request.get("destination")
    if request.get("action") == "mkdir":
        return path == folder or (record["phase"] == upgrade_record.PLACING and path in upgrade_record.FOLDERS)
    return request.get("action") == "rename" and ((path in record["entries"] and target == f"{folder}/{path}") or (path, target) == (folder, upgrade_record.BEFORE_UPGRADE))


async def homes(agents):
    """Every synth whose Home may still have files to move."""
    async with agents._sf() as session:
        rows = (await session.scalars(select(AgentInstanceRow).where(AgentInstanceRow.status.in_(_READABLE), AgentInstanceRow.home_id.is_not(None)).order_by(AgentInstanceRow.created_at, AgentInstanceRow.id))).all()
    found = []
    for row in rows:
        try:
            found.append(InstanceIdentity.from_row(row))
        except (TypeError, ValueError):
            continue
    return found


async def move(agents, instance, step=lambda name: None) -> Outcome:
    """Carry one Home's move on as far as it goes now."""
    try:
        if await record(agents.files, instance.home_id) is not None:
            return Outcome(finished=True)
    except BackingUnavailable:
        return Outcome(waits=UNVERIFIED)
    return await await_drained(HomeMove(agents, instance, step).run())


async def tidy(agents, instance):
    """Take away the folder of earlier files when nothing is left in it: the synth may have emptied it itself."""
    if instance.home_id not in agents.files.moved_homes or await _earlier(agents.files, instance.home_id) is not False:
        return
    try:
        await HomeMove(agents, instance)._held(lambda filesystem: remove_if_empty(filesystem, upgrade_record.BEFORE_UPGRADE))
    except _Waits:
        pass
