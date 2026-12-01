"""Who saved each file of a synth's library, written with the file operation itself.

A row is written, moved or removed in the transaction that confirms the file
change, whether its writer confirms it or the settlement of its receipt. A file
with no row of its own, and none for a folder above it, was written by the synth.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import or_, select

from deerflow.agent_instances.areas import LIBRARY, place
from deerflow.persistence.agent_instances.model import AgentInstanceRow, SynthLibraryEntryRow

MAX_PATH = 1024
UPLOAD = "upload"
SOURCE_KINDS = ("conversation", "assignment", UPLOAD, "before-upgrade")


@dataclass(frozen=True)
class LibraryFile:
    """What a write into the library records with its receipt.

    The free name is chosen and stored before anything is written, so that an
    interrupted write is settled, and recorded, under the name it used.
    """

    saved_by: str
    source_kind: str
    source_id: str | None = None

    def __post_init__(self):
        if self.source_kind not in SOURCE_KINDS or (self.source_id is not None) != (self.source_kind in ("conversation", "assignment")):
            raise ValueError("A library file names where it came from")

    @property
    def own_copy(self) -> bool:
        """A saved file is a copy of its own, never an equal file that somebody else put there."""
        return self.source_kind != UPLOAD

    def request_fields(self, path):
        return {"requested_path": path, "library": {"saved_by": self.saved_by, "source_kind": self.source_kind, "source_id": self.source_id}}


def _under(column, path):
    return or_(column == path, column.startswith(path + "/", autoescape=True))


async def _rows(session, instance_id, path):
    return (await session.scalars(select(SynthLibraryEntryRow).where(SynthLibraryEntryRow.instance_id == instance_id, _under(SynthLibraryEntryRow.path, path)))).all()


def _relative(path):
    found = place(path) if isinstance(path, str) else None
    return found.relative if found is not None and found.kind == LIBRARY and found.relative else None


async def confirmed(session, operation):
    """Bring the library's records in line with one confirmed file change."""
    request = operation.request if isinstance(operation.request, dict) else {}
    action, record = request.get("action"), request.get("library")
    path, destination = _relative(request.get("path")), _relative(request.get("destination"))
    if path is None and destination is None or (action in ("put", "write", "copy") and record is None):
        return
    instance_id = await session.scalar(select(AgentInstanceRow.id).where(AgentInstanceRow.home_id == operation.space_id))
    if instance_id is None:
        return
    if action in ("put", "write", "copy"):
        value = operation.result.get("value") if isinstance(operation.result, dict) else None
        existing = await session.get(SynthLibraryEntryRow, (instance_id, path))
        if existing is not None and isinstance(value, dict) and value.get("deduplicated"):
            return
        # Records of what stood here before it was written over say nothing of this file.
        for row in await _rows(session, instance_id, path):
            await session.delete(row)
        await session.flush()
        session.add(SynthLibraryEntryRow(instance_id=instance_id, path=path, saved_at=datetime.now(UTC), **record))
    elif action in ("rename", "remove"):
        moved = await _rows(session, instance_id, path) if path is not None else []
        kept = [(destination + row.path.removeprefix(path), row.saved_by, row.saved_at, row.source_kind, row.source_id) for row in moved] if destination is not None else []
        for row in [*moved, *(await _rows(session, instance_id, destination) if destination is not None else [])]:
            await session.delete(row)
        await session.flush()
        session.add_all(SynthLibraryEntryRow(instance_id=instance_id, path=name, saved_by=by, saved_at=at, source_kind=kind, source_id=source) for name, by, at, kind, source in kept if len(name) <= MAX_PATH)
    await session.flush()


async def covering(session, instance_id, paths):
    """Each path's record: its own, or that of the nearest folder above it that was saved whole."""
    wanted = {path: ["/".join(path.split("/")[:count]) for count in range(path.count("/") + 1, 0, -1)] for path in paths}
    names = sorted({name for above in wanted.values() for name in above})
    found = {}
    for start in range(0, len(names), 400):
        rows = await session.scalars(select(SynthLibraryEntryRow).where(SynthLibraryEntryRow.instance_id == instance_id, SynthLibraryEntryRow.path.in_(names[start : start + 400])))
        found.update((row.path, row) for row in rows)
    return {path: next((found[name] for name in above if name in found), None) for path, above in wanted.items()}


async def own(session, instance_id, path):
    """The record of exactly this file, or None."""
    return await session.get(SynthLibraryEntryRow, (instance_id, path), with_for_update=True, populate_existing=True)
