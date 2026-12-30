"""The files in which the default backend kept people's memories before they were rows.

``move`` takes them into the database once, before anybody is answered, and removes them.
Nothing reads them afterwards. What it cannot read stays where it is, that memory begins
empty, and ``MemoryClearingRow.files`` says so (``KEPT``), so that no later start tries again.
``remove`` deletes the files a memory still has, whatever became of them.

The memory of an installation without accounts is no person's, and it stays a file.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

from sqlalchemy import insert, select, text, update
from sqlalchemy.orm import Session

from deerflow.agents.memory.backends.deermem.deermem.core.paths import (
    DEFAULT_AGENT_BUCKET,
    agent_facts_directory,
    agent_metadata_directory,
    agent_watermark_path,
    memory_file_path,
    retrieval_index_directory,
    safe_user_id,
    validate_agent_name,
)
from deerflow.agents.memory.backends.deermem.deermem.core.retrieval import forget_user
from deerflow.agents.memory.backends.deermem.deermem.core.storage import (
    FileMemoryStorage,
    MemoryLockTimeout,
    _is_extraction_watermark,
    _parse_fact_markdown,
    _process_file_lock,
    _scope_dict,
)
from deerflow.agents.memory.database_pool import MemoryPool
from deerflow.persistence import memory_items
from deerflow.persistence.memory_clearings import WHOLE, MemoryClearingRow
from deerflow.persistence.memory_items import MemoryItemRow, PersonMemoryMarkRow, of_person
from deerflow.persistence.user.model import UserRow

logger = logging.getLogger(__name__)

MOVED, KEPT = "moved", "kept"
# A whole clearing rules out all old files, including those of agents with no row.
CLEARED_ALL = "cleared_all"
# How long a start waits for another one that is moving, and one person's transaction may take.
WAIT_SECONDS, PERSON_SECONDS = 600.0, 120.0
_LOCK_KEY = 7_203_114_586_231_004
# How the storage's own file name for a person's id ends if that id could not be one.
_NOT_THE_ID = re.compile(r"-[0-9a-f]{16}\Z")
# The main chat's folder in installations from before it had one of its own; a custom agent of that name has a definition there.
_FORMER_MAIN = "lead-agent"


class Moved(NamedTuple):
    """How many people's memories were moved, and how many single memories stay in files."""

    people: int
    kept: int


class _Read(NamedTuple):
    """One memory as its files have it. ``marks``: how far each conversation was learned, the latest last; ``None`` if that cannot be read."""

    items: list[dict[str, Any]]
    marks: dict[str, list[str]] | None


# --- which files -----------------------------------------------------------------------------


def _linked_person(manifest: Path) -> bool:
    person = manifest.parent
    return person.parent.is_symlink() or person.is_symlink()


def _linked_source(manifest: Path) -> bool:
    """Even a read can recover a journal or migrate another bucket. Check the person's memory paths before loading any of them."""
    person = manifest.parent
    agents = person / "agents"
    if _linked_person(manifest) or any(path.is_symlink() for path in (agents, manifest, person / ".memory.lock", person / ".memory.journal.json")):
        return True
    trees = [person / ".recovery"]
    for folder in agents.iterdir() if agents.is_dir() else ():
        if folder.is_symlink() or (folder / manifest.name).is_symlink():
            return True
        trees.extend((folder / "facts", folder / ".metadata"))
    while trees:
        path = trees.pop()
        if path.is_symlink():
            return True
        if path.is_dir():
            with os.scandir(path) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        return True
                    if entry.is_dir():
                        trees.append(Path(entry.path))
    return False


def _files_of(manifest: Path, agent: str) -> list[Path]:
    """What there is of one memory in a person's folder, never an agent's definition. ``agent`` is ``DEFAULT_AGENT_BUCKET`` for the main chat."""
    folder = agent_facts_directory(manifest, agent).parent
    holders = [manifest.parent] if agent == DEFAULT_AGENT_BUCKET else []
    paths = []
    if not folder.parent.is_symlink() and not folder.is_symlink():
        holders.append(folder)
        paths += [folder / "facts", agent_metadata_directory(manifest, agent)]
    for holder in holders:
        paths += [holder / manifest.name, holder / f"{manifest.name}.v1.bak", *(holder.glob(f".{manifest.name}.*.tmp") if holder.is_dir() else ())]
    if agent == DEFAULT_AGENT_BUCKET:
        former = manifest.parent / "agents" / _FORMER_MAIN
        if not former.parent.is_symlink() and not former.is_symlink() and not (former / "config.yaml").is_file():
            paths += [former / "facts", former / ".metadata", former / manifest.name]
        # The person's, and nobody else asks for them once the main chat's memory is not in files.
        paths += [manifest.parent / ".memory.journal.json", manifest.parent / ".memory.lock"]
    return [path for path in paths if path.is_symlink() or path.exists()]


def _agents_in(manifest: Path) -> list[str]:
    """The agents, the main chat first, of which there are files here."""
    if _linked_person(manifest):
        return []
    agents, found = manifest.parent / "agents", [DEFAULT_AGENT_BUCKET]
    for folder in sorted(agents.iterdir()) if not agents.is_symlink() and agents.is_dir() else ():
        if folder.is_symlink():
            continue
        try:
            validate_agent_name(folder.name)
        except ValueError:
            continue
        former = folder.name == _FORMER_MAIN and not (folder / "config.yaml").is_file()
        if folder.is_dir() and folder.name == folder.name.lower() and folder.name != DEFAULT_AGENT_BUCKET and not former:
            found.append(folder.name)
    return [agent for agent in found if _files_of(manifest, agent)]


def _remove_path(path: Path) -> None:
    if not path.is_symlink() and path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _remove(manifest: Path, agent: str) -> None:
    folder = agent_facts_directory(manifest, agent).parent
    if _linked_person(manifest):
        return
    for path in _files_of(manifest, agent):
        _remove_path(path)
    if folder.parent.is_symlink() or folder.is_symlink():
        return
    for empty in (folder, folder.parent):
        try:
            empty.rmdir()
        except OSError:
            break


def remove(config: Any, user_id: str, agent_name: str | None = None) -> None:
    """Take away the files of one memory, or without *agent_name* of all of the person's; an error if one stays."""
    manifest = memory_file_path(config, user_id=user_id)
    for agent in _agents_in(manifest) if agent_name is None else [agent_name.lower()]:
        _remove(manifest, agent)
    if agent_name is None and not _linked_person(manifest):
        # A save copies facts and the manifest here before its journal names the agent.
        _remove_path(manifest.parent / ".recovery")


# --- reading ---------------------------------------------------------------------------------


def _id_of(folder: Path) -> str:
    """The id of the person whose folder this is. One that could not name a folder is in their items."""
    if _NOT_THE_ID.search(folder.name):
        for path in folder.glob("agents/*/facts/**/*.md"):
            try:
                user_id = _parse_fact_markdown(path)["scope"]["userId"]
            except Exception:  # noqa: BLE001 -- said when that memory is read
                continue
            if isinstance(user_id, str) and user_id and safe_user_id(user_id) == folder.name:
                return user_id
    return folder.name


def _storable(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    for item in items:
        memory_items._columns(item, now, {})
    return items


def _read(files: FileMemoryStorage, manifest: Path, agent: str, user_id: str) -> _Read:
    items = _storable(files.load(agent, user_id=user_id)["facts"])
    try:
        path = agent_watermark_path(manifest, agent)
        found = files._read_json_sidecar(path, expected_type=dict) if path.exists() else {}
        marks = found if all(map(_is_extraction_watermark, found.values())) and (found or not path.exists()) else None
    except Exception:  # noqa: BLE001 -- the items are worth moving without them
        marks = None
    return _Read(items, marks)


def _unreadable(files: FileMemoryStorage, manifest: Path, agent: str, user_id: str) -> Path:
    """The first file that the storage could not read, or the memory's folder if none is to blame alone."""
    for path in sorted(agent_facts_directory(manifest, agent).glob("**/*.md")):
        try:
            _storable([files._validate_loaded_fact(_parse_fact_markdown(path), path, user_id=user_id, agent_name=agent)])
        except Exception:  # noqa: BLE001 -- as in ``_read_person``
            return path
    legacy = files._legacy_agent_memory_path(manifest, agent)
    for path in (legacy, manifest):
        try:
            files._load_memory_file(path)
        except Exception:  # noqa: BLE001 -- as in ``_read_person``
            return path
    return legacy if legacy.exists() else manifest.parent


def _read_person(files: FileMemoryStorage, manifest: Path, agents: list[str], user_id: str) -> dict[str, _Read | None]:
    """Each memory, or ``None`` for one that cannot be read."""
    found: dict[str, _Read | None] = {}
    for agent in agents:
        try:
            found[agent] = _read(files, manifest, agent, user_id)
        except MemoryLockTimeout:
            raise
        except Exception as error:  # noqa: BLE001 -- people can edit these files, so anything can be in them
            # Not its words, which can quote the file.
            logger.warning("A memory of %s could not be read and stays in files (%s): %s", user_id, type(error).__name__, _unreadable(files, manifest, agent, user_id))
            found[agent] = None
    return found


# --- storing ---------------------------------------------------------------------------------


def _store(session: Session, held: memory_items.Held, read: _Read, *, scope: dict[str, str | None], most_marks: int) -> None:
    """Add these to what is there. A text that is there already is not added again."""
    row, now = MemoryItemRow, datetime.now(UTC)
    there = session.execute(select(row.id, row.same).where(memory_items.where(held.memory))).all()
    ids, texts = {found.id for found in there}, {found.same for found in there}
    items = []
    for item in read.items:
        same = memory_items.same_text(item["content"])
        if same not in texts:
            texts.add(same)
            items.append({key: value for key, value in item.items() if key != "id" or value not in ids})
    if items:
        stored = memory_items.apply_changes(session, held, {"upserts": items}, scope=scope, expected_revision=held.row.revision)
        used = {item["id"]: memory_items._moment(item["updatedAt"], now) for item in stored}
        numbers = session.execute(select(row.n, row.id).where(memory_items.where(held.memory))).all()
        session.execute(update(row), [{"n": found.n, "used_at": min(used[found.id], now)} for found in numbers if found.id in used])
    this = {"user_id": held.memory.user_id, "agent_name": held.memory.agent_name}
    if read.marks is None:
        # Nobody can say how far the conversations were learned. So all count as learned until now.
        column = "main_cleared_at" if held.memory.agent_name == WHOLE else "cleared_at"
        setattr(held.row, column, max(getattr(held.row, column) or now, now))
        return
    known = set(session.scalars(select(PersonMemoryMarkRow.thread_id).filter_by(**this)))
    marks = [(thread, mark) for thread, mark in read.marks.items() if thread not in known and _fits(thread, mark)][-most_marks if most_marks > 0 else None :]
    if marks:
        # In the order in which they were set, and before any that is set from now on.
        first = now - timedelta(microseconds=len(marks))
        session.execute(insert(PersonMemoryMarkRow), [{**this, "thread_id": thread, "mark": mark, "handed_at": first + timedelta(microseconds=place)} for place, (thread, mark) in enumerate(marks)])


def _fits(thread: str, mark: list[str]) -> bool:
    from deerflow.agents.memory.database_storage import _MARK_CHARS

    return "\0" not in thread and not any("\0" in part for part in mark) and len(thread) <= PersonMemoryMarkRow.thread_id.type.length and sum(map(len, mark)) <= _MARK_CHARS


class _Before(NamedTuple):
    files: str = ""
    number: int = 0


def _states(session: Session, user_id: str) -> tuple[bool, dict[str, _Before]]:
    """The account and each memory's clearing state before reading the files."""
    row, person = MemoryClearingRow, of_person(user_id).user_id
    gone = session.scalar(select(UserRow.released_at).where(UserRow.id == user_id)) is not None
    rows = session.execute(select(row.agent_name, row.files, row.number).where(row.user_id == person))
    return gone, {agent or DEFAULT_AGENT_BUCKET: _Before(files, number) for agent, files, number in rows}


def _move_person(pool: MemoryPool, files: FileMemoryStorage, manifest: Path, agents: list[str], user_id: str) -> tuple[bool, int]:
    """Whether anything of this person was moved, and how many of their memories were kept in files."""
    gone, before = pool.read(lambda session: _states(session, user_id))
    states = {agent: state.files for agent, state in before.items()}
    if states.get(DEFAULT_AGENT_BUCKET) == CLEARED_ALL:
        states.update(dict.fromkeys(agents, MOVED))
    read = {} if gone else _read_person(files, manifest, [agent for agent in agents if not states.get(agent)], user_id)

    def store(session: Session) -> tuple[bool, int]:
        # Held, so that the deletion of the account comes before or after.
        if session.scalar(select(UserRow.released_at).where(UserRow.id == user_id).with_for_update(read=True)) is not None:
            states.update(dict.fromkeys(agents, MOVED))
            return False, 0
        moved, kept = False, 0
        main = None
        for agent, found in read.items():
            held = memory_items.lock(session, of_person(user_id, agent))
            # A clear may have committed after we read the files. The main row
            # stays locked until the end of this person's transaction.
            if main is None:
                main = memory_items.deletions_of(session, held)
                if main.files == CLEARED_ALL:
                    states.update(dict.fromkeys(agents, MOVED))
                    return False, 0
            if held.row.files:
                states[agent] = held.row.files
                continue
            if held.row.number != before.get(agent, _Before()).number:
                held.row.files = states[agent] = MOVED
            elif found is not None:
                _store(session, held, found, scope=_scope_dict(user_id, agent), most_marks=files._config.watermark_max_keys)
                held.row.files = states[agent] = MOVED
                moved = True
            else:
                held.row.files = states[agent] = KEPT
                kept += 1
            session.flush()
        return moved, kept

    result = pool.write(store, seconds=PERSON_SECONDS) if read or gone else (False, 0)
    # In the database it is safe now, and the next start removes what this one does not get to.
    for agent in agents:
        if states[agent] == MOVED:
            _remove(manifest, agent)
    # Loading an old agent can create a shared summary and lock where neither
    # existed. Leave them for recovery if any of the reads failed.
    if DEFAULT_AGENT_BUCKET not in agents and read and all(states[agent] == MOVED for agent in agents):
        if not _linked_person(manifest) and not (manifest.parent / ".memory.journal.json").exists():
            manifest.unlink(missing_ok=True)
            (manifest.parent / ".memory.lock").unlink(missing_ok=True)
    return result


# --- the move --------------------------------------------------------------------------------


@contextmanager
def _alone(pool: MemoryPool, root: Path) -> Iterator[None]:
    """One program at a time moves what is in this database."""
    if pool.engine.dialect.name != "postgresql":
        with _process_file_lock(root / ".memory-move.lock", WAIT_SECONDS):
            yield
        return
    with pool.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        until = time.monotonic() + WAIT_SECONDS
        while not connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": _LOCK_KEY}):
            if time.monotonic() >= until:
                raise MemoryLockTimeout("Another program is still moving people's memories into the database")
            time.sleep(0.2)
        try:
            yield
        finally:
            connection.scalar(text("SELECT pg_advisory_unlock(:key)"), {"key": _LOCK_KEY})


def file_settings(memory: Any) -> Any:
    """The default backend's file locations, also when another backend is in use."""
    from deerflow.agents.memory.backends.deermem.deermem.config import DeerMemConfig
    from deerflow.agents.memory.manager import resolve_deermem_storage_path

    settings = memory.backend_config
    keys = ("manifest_filename", "retrieval_index_path", "file_lock_timeout_seconds", "watermark_max_keys")
    return DeerMemConfig(storage_path=resolve_deermem_storage_path(settings), retrieval_adapter="", **{key: settings[key] for key in keys if settings.get(key) is not None})


def move_at_start(memory: Any, database: Any) -> None:
    """Before serving, move the installation's own memory files, even if learning is off."""
    from deerflow.agents.memory.database_storage import kept_in_database

    if memory is None or not kept_in_database(memory, database):
        return
    try:
        with closing(MemoryPool(database.app_sync_sqlalchemy_url)) as pool:
            move(pool, file_settings(memory))
    except Exception as error:  # noqa: BLE001 -- the message can hold private text or a database address
        logger.error("People's memories could not be moved into the database (%s)", type(error).__name__)
        raise RuntimeError("People's memories could not be moved into the database") from None


def move(pool: MemoryPool, config: Any) -> Moved:
    """Take what the files under *config* remember of people into the database, each person in one transaction, and remove the files.

    Again it does only what is left to do, and nothing once no person has files.
    """
    config = config.model_copy(update={"retrieval_adapter": ""})
    name = config.manifest_filename
    users = memory_file_path(config, user_id="any").parent.parent
    if users.is_symlink() or not users.is_dir():
        return Moved(0, 0)
    files, people, kept = FileMemoryStorage(config), 0, 0
    index = retrieval_index_directory(config.storage_path, config.retrieval_index_path)
    with _alone(pool, users.parent):
        for folder in sorted(users.iterdir()):
            if safe_user_id(folder.name) != folder.name or folder.is_symlink() or not folder.is_dir():
                continue
            manifest = folder / name
            if _linked_source(manifest):
                logger.warning("Leaving memory files with symbolic links in %s", folder)
                continue
            agents = _agents_in(manifest)
            if not agents:
                continue
            user_id = _id_of(folder)
            moved, stay = _move_person(pool, files, manifest, agents, user_id)
            people, kept = people + moved, kept + stay
            if index is not None:
                try:
                    forget_user(index, user_id)
                except sqlite3.Error as error:
                    logger.warning("The search index of the files keeps what it holds of %s (%s)", folder.name, type(error).__name__)
    if people or kept:
        logger.info("The memories of %d people were moved into the database; %d memories could not be read and stay in files", people, kept)
    return Moved(people, kept)
