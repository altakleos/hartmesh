"""Where paths that were stored before the upgrade are read now, and by whom.

Nothing stored is rewritten. A file a conversation was shown, and a file an
assignment was given, is named by the path it had then; the record of the move
says where it lies now.
"""

import stat
from datetime import UTC, datetime

from sqlalchemy import select

from deerflow.agent_instances import upgrade_move
from deerflow.agent_instances.areas import ASSIGNMENT, LIBRARY, place, presented
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime.runs.delivery import DELIVERY_EVENT_TYPE, presented_paths
from deerflow.spaces import upgrade_record
from deerflow.spaces.backings import BackingUnavailable
from deerflow.spaces.filesystem import UnsafeSpacePath
from deerflow.utils.file_io import await_drained, run_file_io

OUTPUTS = "outputs"
UNAVAILABLE = {"kind": "unavailable", "current_contents": "not_checked"}


async def presented_here(events, thread_id, relative) -> bool:
    """Whether a run of this thread presented this file of the old outputs."""
    for event in await events.list_thread_events(thread_id, DELIVERY_EVENT_TYPE):
        content = event.get("content")
        if isinstance(content, dict) and any(presented(path) == (None, relative) for path in presented_paths(content)):
            return True
    return False


async def presented_root(files, home_id, events, thread_id, relative) -> str | None:
    """The folder an old presented path is read from in this thread, or None when it opens nothing here."""
    record = await upgrade_move.record(files, home_id)
    if record is None or events is None or not await presented_here(events, thread_id, relative):
        return None
    # Until each conversation has a folder of its own, runs still present into the Home's
    # outputs; a conversation begun before the move finds its earlier ones where they landed.
    if OUTPUTS in record["landed"] and await _began_before(files, thread_id, record):
        return record["landed"][OUTPUTS]
    return OUTPUTS


async def _began_before(files, thread_id, record) -> bool:
    async with files.registry._sf() as session:
        began = await session.scalar(select(ThreadMetaRow.created_at).where(ThreadMetaRow.thread_id == thread_id))
    if began is None:
        return False
    began = began.replace(tzinfo=UTC) if began.tzinfo is None else began
    return began < datetime.fromisoformat(record["completed_at"])


def for_everyone(path) -> bool:
    """Whether a stored source on a synth's Home lies where everyone with access to it may open it."""
    where = place(path)
    return where is None or where.kind in (LIBRARY, ASSIGNMENT)


def _walk(value, change):
    if isinstance(value, list):
        return [_walk(item, change) for item in value]
    if isinstance(value, dict):
        return change(value) if value.get("kind") == "space_file" else {key: _walk(item, change) for key, item in value.items()}
    return value


def _present(volume, paths):
    found = set()
    with volume.filesystem() as filesystem:
        for path in paths:
            try:
                if stat.S_ISREG(filesystem.entry_stat(path).st_mode):
                    found.add(path)
            except (OSError, UnsafeSpacePath):
                continue
    return found


async def shown(agents, value):
    """Stored sources as a person sees them: which lie in the folder only the owner opens, and which are gone."""
    sources = []
    _walk(value, lambda source: sources.append(source) or source)
    if not sources:
        return value
    spaces = {source.get("space_id") for source in sources}
    async with agents._sf() as session:
        homes = set(await session.scalars(select(AgentInstanceRow.home_id).where(AgentInstanceRow.home_id.in_(spaces))))
        # What a person gave from their own files before the upgrade opens for nobody.
        personal = set(await session.scalars(select(SpaceRow.id).where(SpaceRow.id.in_(spaces - homes), SpaceRow.custody_kind != "company")))
    records, present = {}, {}
    for home_id in homes:
        try:
            records[home_id] = record = await upgrade_move.record(agents.files, home_id)
            paths = {upgrade_record.resolve(record, source["path"]) for source in sources if source.get("space_id") == home_id and upgrade_record.moved(record, source["path"])}
            present[home_id] = await await_drained(run_file_io(_present, await upgrade_move._volume(agents.files, home_id), paths)) if paths else set()
        except (BackingUnavailable, OSError):
            records[home_id] = None

    def view(source):
        record = records.get(source.get("space_id"))
        if source.get("space_id") in personal:
            return dict(UNAVAILABLE)
        if not upgrade_record.moved(record, source["path"]):
            return {**source, "before_upgrade": False}
        if upgrade_record.resolve(record, source["path"]) not in present[source["space_id"]]:
            return dict(UNAVAILABLE)
        return {**source, "before_upgrade": True}

    return _walk(value, view)


async def of_conversation(execution) -> dict[str, str]:
    """Where ``uploads`` and ``outputs`` landed, for a conversation that began before the move was complete."""
    files, home_id = execution.authority.instances.files, execution.instance.home_id
    record = files.moved_homes.get(home_id)
    landed = {name: record["landed"][name] for name in ("uploads", OUTPUTS) if name in record["landed"]} if record is not None else {}
    return landed if landed and await _began_before(files, execution.thread_id, record) else {}


async def told(execution, value):
    """Stored sources as the run reads them: each at the place it lies in now."""
    home_id = execution.instance.home_id
    record = await upgrade_move.record(execution.authority.instances.files, home_id)

    def view(source):
        return {**source, "path": upgrade_record.resolve(record, source["path"])} if source.get("space_id") == home_id else source

    return _walk(value, view)
