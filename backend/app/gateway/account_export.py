"""Download all my data: one person's own work, prepared on the data disk, downloaded, then deleted.

A person starts it from their own browser session, and it only ever reads the
caller's own data (``app.gateway.routers.account_export``): the conversations
the thread store records under their id, the files under their own user
directory, projects, preferences, memory, schedules and custom agents. There is no user-id
parameter and no administrator path, so no one can export another person's
work.

The archive::

    README.md                             what is in it, in words: each conversation's title and folder, what was left out and why
    manifest.json                         who, when, which release, and every file with its size and SHA-256
    conversations/<folder>/transcript.md      the conversation as the page shows it (app.gateway.transcript)
    conversations/<folder>/transcript.json
    conversations/<folder>/files/uploads/...  everything in the conversation's user-data directories,
    conversations/<folder>/files/outputs/...  presented or not, except the reserved directories
    conversations/<folder>/files/workspace/...
    my-files/...                          the person's own files, kept across conversations
    my-skills/...                         the skills the person made
    memory.json                           what GET /api/memory/export returns
    scheduled-tasks.json                  each schedule's definition
    agents.json                           each custom agent's definition, where the feature is on
    agents/<name>/memory.json             what each custom agent remembers
    synth-memories/<id>/memory.json       what the person and one synth have between them, also
                                          without access any more; it is named only with access
    projects.json                         active and archived projects, documents and conversation membership
    projects/<id>/documents/<id>/...       originals and existing converted Markdown, excluding trash
    preferences.json                      the person's saved UI preferences
    team-stays.json                       the person's current and past team memberships, if any
    telegram.json                         the person's Telegram settings, their bots without
                                          tokens, and their acts without bodies; a synth is
                                          named only while the person has access to it
    service-questions.json                questions connected services asked the person, and
                                          the answers; written only when there are any
    synth-jobs.json                       what each synth the person owns was made for; written
                                          only when there is one with a job

It holds no credential: no token, provider key or connection secret is in any
of these, and nothing an administrator configured for the whole company. The
reserved directories (tool-result spill, browser frames, MCP servers' own
state) are process state, not the person's work, and are left out.

It is built into a private directory under ``Paths.exports_dir()`` after a
free-space check, split into numbered parts past ``part_bytes``, and deleted
``REDOWNLOAD_SECONDS`` after its last part was downloaded, when nothing has
been downloaded for ``expires_after_seconds``, or when the Gateway stops or
starts. A file that cannot be archived safely -- a link, a hard link, a name
Windows cannot hold, one that changed, vanished or could not be read while
it was copied -- is left out and named under the manifest's ``skipped``, so
the person can tell the archive is complete.

The jobs live in this process, so the service runs only where one Gateway
process serves every request (:func:`runs_in_this_process`).

The logs carry counts and sizes, never a title, a file name, a path below the
user directory or any content: one export walks every file a person owns, and
naming them would write their whole file list in one pass. For the same
reason no exception is logged with its message.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import hashlib
import json
import logging
import os
import secrets
import shutil
import stat
import threading
import time
import tomllib
import unicodedata
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cache
from itertools import batched
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select

from app.gateway import transcript
from app.gateway.artifact_archive import ArtifactArchiveError, copy_file, reserved_dir_names, unsafe_entry_parts
from deerflow.access import files as files_access
from deerflow.access import synths as agent_access
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.config import agents_config
from deerflow.config.account_export_config import AccountExportConfig
from deerflow.config.agents_api_config import get_agents_api_config
from deerflow.config.paths import Paths
from deerflow.constants import MCP_INTERNAL_DIRNAME
from deerflow.files.store import DescriptorSource
from deerflow.persistence.agents import get_agent_store
from deerflow.persistence.agents.file import FileAgentStore
from deerflow.utils.file_io import await_drained
from deerflow.utils.thread_id import thread_id_from_storage_name, thread_storage_name

logger = logging.getLogger(__name__)


def owned_agent_documents(user_id: str) -> list[dict] | None:
    """Each custom agent this person made, as ``GET /agents`` describes it; ``None`` where the feature is off.

    Blocking IO (the agent store); call it off the event loop.
    """
    from app.gateway.routers.agents import _agent_config_to_response

    if not get_agents_api_config().enabled:
        return None
    documents = []
    unreadable = 0
    store = get_agent_store()
    if isinstance(store, FileAgentStore):
        # Only the person's own directory: the store's listing also offers the
        # legacy shared agents, which everyone sees and nobody owns. Read one
        # by one so an unreadable agent is counted and never named in a log.
        root = agents_config.get_paths().user_agents_dir(user_id)
        names = sorted(entry.name for entry in root.iterdir() if not entry.is_symlink() and entry.is_dir() and (entry / "config.yaml").is_file()) if root.is_dir() else []
        owned = []
        for name in names:
            try:
                owned.append(store.get(name, user_id=user_id))
            except Exception:  # noqa: BLE001 - one bad agent must not hide the rest; its message can quote the person's file
                unreadable += 1
    else:
        owned = store.list(user_id=user_id)
    for agent in owned:
        try:
            documents.append(_agent_config_to_response(agent, include_soul=True, user_id=user_id).model_dump(mode="json"))
        except Exception:  # noqa: BLE001 - one agent that cannot be read must not keep the rest from the person; its message can quote the file
            unreadable += 1
    if unreadable:
        logger.warning("Left %d unreadable custom agents out of a listing", unreadable)
    return documents


async def memory_export_document(user_id: str, *, agent_name: str | None = None) -> dict[str, Any] | None:
    """The document ``GET /memory/export`` answers for this person, or ``None`` when the backend keeps no full document.

    ``agent_name``: what that custom agent remembers instead of the person's
    own memory.
    """
    from fastapi import HTTPException

    from app.gateway.routers import memory as memory_router

    try:
        manager, selected_agent = await memory_router.memory_of_person(user_id, agent_name)
        memory_data = await memory_router._get_memory_or_501(manager, user_id, "export memory", agent_name=selected_agent)
    except HTTPException as exc:
        if exc.status_code == 501:
            return None
        raise
    return await asyncio.to_thread(lambda: memory_router.memory_response(memory_data).model_dump(mode="json", exclude_none=True))


async def synth_memory_export_document(user_id: str, synth_id: str) -> dict[str, Any] | None:
    """What this person has with this synth alone, and which synth it is; ``None`` if there is nothing.

    It is the person's, so it is here also when they have lost access. Then the synth's name is not theirs to know.
    """
    from app.gateway.routers import memory as memory_router
    from deerflow.agents.memory import reach
    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.persistence.engine import get_session_factory

    try:
        manager = await reach.with_synth(user_id, synth_id)
    except KeyError:
        return None  # Deleted since it was listed, and this with it.
    memory = await asyncio.to_thread(manager.get_memory, user_id=user_id)
    if not memory.get("facts"):
        return None
    async with get_session_factory()() as session:
        name = await session.scalar(select(AgentInstanceRow.name).where(AgentInstanceRow.id == synth_id)) if await agent_access.access(session, synth_id, user_id) else None
    document = await asyncio.to_thread(lambda: memory_router.memory_response(memory).model_dump(mode="json", exclude_none=True))
    return {"synth_id": synth_id, **({"synth_name": name} if name else {}), **document}


async def _agents_with_memories(user_id: str) -> list[str]:
    """A memory may outlive the file that defined the agent."""
    from deerflow.agents.memory import reach

    manager = await reach.of_person(user_id)
    names = getattr(manager, "agent_memories", None)
    return await asyncio.to_thread(names, user_id) if names else []


async def preferences_export_document(user_id: str) -> dict[str, Any] | None:
    """Only durable user settings, never arbitrary rows or operator configuration."""
    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.first_page import FirstPageRepository
    from deerflow.persistence.user.preferences import UserPreferencesRepository

    sessions = get_session_factory()
    if sessions is None:
        return None
    stored = await UserPreferencesRepository(sessions).get(user_id)
    document = {key: stored[key] for key in PREFERENCE_FIELDS if key in stored}
    rows = await FirstPageRepository(sessions).rows(user_id)
    if rows:
        document["first_page"] = [
            {"row": key, "days": list(row.days), "used_at": row.used_at.isoformat() if row.used_at else None} | ({"settled_at": row.settled_at.isoformat()} if row.settled_at else {}) for key, row in sorted(rows.items())
        ]
    return document


async def service_questions_export_document(user_id: str) -> list[dict[str, Any]] | None:
    """The questions connected services asked the person, without the services' opaque state; ``None`` without any."""
    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.service_questions import ServiceQuestionRepository

    sessions = get_session_factory()
    rows = await ServiceQuestionRepository(sessions).for_requester(user_id) if sessions is not None else []
    return [{key: value.isoformat() if hasattr(value, "isoformat") else value for key, value in row.items()} for row in rows] or None


async def model_choices_export_document(user_id: str) -> list[dict[str, Any]] | None:
    """The model and thinking time the person chose for each conversation; ``None`` without any."""
    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.thread_model_choices import ThreadModelChoices

    sessions = get_session_factory()
    rows = await ThreadModelChoices(sessions).of(user_id) if sessions is not None else []
    return [{**row, "changed_at": row["changed_at"].isoformat()} for row in rows] or None


async def password_links_export_document(user_id: str) -> list[dict[str, Any]] | None:
    """When the person got a link to choose their password and what became of it, without the key's hash; ``None`` without any."""
    from sqlalchemy import select

    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.user.password_link import PasswordLinkRow

    sessions = get_session_factory()
    if sessions is None:
        return None
    columns = [column for column in PasswordLinkRow.__table__.c if column.name != "key_hash"]
    async with sessions() as session:
        rows = (await session.execute(select(*columns).where(PasswordLinkRow.account_id == user_id).order_by(PasswordLinkRow.made_at, PasswordLinkRow.id))).mappings().all()
    return _plain_rows(rows)


async def administrator_sources_export_document(user_id: str) -> list[dict[str, Any]] | None:
    """Where the person's administrator role comes from; ``None`` for somebody without it."""
    from sqlalchemy import select

    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.user.administrator_source import AdministratorSourceRow

    sessions = get_session_factory()
    if sessions is None:
        return None
    async with sessions() as session:
        rows = (await session.execute(select(*AdministratorSourceRow.__table__.c).where(AdministratorSourceRow.account_id == user_id).order_by(AdministratorSourceRow.source))).mappings().all()
    return _plain_rows(rows)


async def team_stays_export_document(user_id: str) -> list[dict[str, Any]] | None:
    """Export only the person's own intervals and the role held at the end of each."""
    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.readers import reader_session
    from deerflow.persistence.team_history import stays

    sessions = get_session_factory()
    if sessions is None:
        return None
    async with reader_session(sessions) as session:
        return _plain_rows({"team_id": row.team_id, "joined_at": row.joined_at, "left_at": row.left_at, "role": row.role} for row in await stays(session, user_id))


def _plain_rows(rows: Any) -> list[dict[str, Any]] | None:
    def plain(value: Any) -> Any:
        if isinstance(value, datetime) and value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.isoformat() if hasattr(value, "isoformat") else value

    return [{key: plain(value) for key, value in row.items()} for row in rows] or None


async def synth_jobs_export_document(user_id: str) -> list[dict[str, Any]] | None:
    """What stays with the synths this person owns of the jobs they were made from; ``None`` without any."""
    from deerflow.config import synth_start
    from deerflow.persistence.agent_instances.model import AgentInstanceJobRow, AgentInstanceRow
    from deerflow.persistence.engine import get_session_factory

    sessions = get_session_factory()
    if sessions is None or not synth_start.SYNTH_START_READY:
        return None
    query = (
        select(AgentInstanceRow.name, AgentInstanceJobRow)
        .join(AgentInstanceJobRow, AgentInstanceJobRow.instance_id == AgentInstanceRow.id)
        .where(agent_access.owned_by(AgentInstanceRow, user_id), AgentInstanceRow.status != "deleted")
        .order_by(AgentInstanceRow.created_at, AgentInstanceRow.id)
    )
    async with sessions() as session:
        rows = (await session.execute(query)).all()
    documents = []
    for name, job in rows:
        hidden = job.hidden_at.isoformat() if job.hidden_at else None
        made_for = {"synth_id": job.instance_id, "synth_name": name, "title": job.title, "text": job.text, "needs": job.needs, "first": job.first}
        documents.append({**made_for, "first_conversation": job.first_thread_id, "files_given": job.given, "card_hidden_at": hidden})
    return documents or None


async def telegram_export_document(user_id: str) -> dict[str, Any] | None:
    """A person's Telegram rows. Tokens and act bodies never enter this document."""
    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramBotLinkRow, TelegramPersonSettingsRow

    sessions = get_session_factory()
    if sessions is None:
        return None

    def time(minute: int) -> str:
        return f"{minute // 60:02d}:{minute % 60:02d}"

    def stamp(value: Any) -> str | None:
        return None if value is None else value.isoformat()

    async with sessions() as session:
        settings = await session.get(TelegramPersonSettingsRow, user_id)
        links = list(await session.scalars(select(TelegramBotLinkRow).where(TelegramBotLinkRow.owner_user_id == user_id).order_by(TelegramBotLinkRow.created_at, TelegramBotLinkRow.id)))
        acts = list(await session.scalars(select(TelegramActRow).where(TelegramActRow.owner_user_id == user_id).order_by(TelegramActRow.created_at, TelegramActRow.id)))
        # A synth is named only to a person who has access to it: an unshare takes its id away from what they
        # download. One that was deleted while they had access stays named, as it does in the bot's own notice.
        references = {link.agent_ref for link in links if link.agent_kind == "instance"} | {act.instance_id for act in acts if act.instance_id}
        named = await _telegram_synths(session, user_id, references)
    if settings is None and not links:
        return None
    return {
        "settings": None
        if settings is None
        else {
            "timezone": settings.timezone,
            "locale": settings.locale,
            "quiet_enabled": settings.quiet_enabled,
            "quiet_start": time(settings.quiet_start_minute),
            "quiet_end": time(settings.quiet_end_minute),
            "notify": settings.notify,
            "summary_enabled": settings.summary_enabled,
            "summary_time": time(settings.summary_minute),
            "voice_agreed_for": settings.voice_agreed_for,
            "voice_agreed_at": stamp(settings.voice_agreed_at),
        },
        "bots": [
            {
                "id": link.id,
                "agent_kind": link.agent_kind,
                "agent_ref": link.agent_ref if link.agent_kind != "instance" or link.agent_ref in named else None,
                "bot_username": link.bot_username,
                "origin": link.origin,
                "state": link.state,
                "health": link.health,
                "connected_as": link.connected_name,
                "created_at": stamp(link.created_at),
                "connected_at": stamp(link.connected_at),
            }
            for link in links
        ],
        "acts": [
            {"id": act.id, "kind": act.kind, "state": act.state, "reason": act.reason, "bot_id": act.bot_id, "instance_id": act.instance_id, "work_id": act.work_id, "request_id": act.request_id, "created_at": stamp(act.created_at)}
            for act in acts
            if act.instance_id is None or act.instance_id in named
        ],
    }


async def _telegram_synths(session, user_id, references):
    """Current access to the named synths, including retained Telegram history for deleted synths."""
    people = agent_access.people()
    allowed = set()
    for batch in batched(references, 500):
        allowed.update(await session.scalars(select(people.c.instance_id).where(agent_access.granted_to(people.c, user_id), people.c.instance_id.in_(batch))))
    return allowed


MANIFEST_NAME = "manifest.json"
README_NAME = "README.md"
SYNTH_MEMORIES = "synth-memories"
FORMAT = "account-export"
FORMAT_VERSION = 1

#: A conversation's directories that are the person's work, in archive order.
USER_DATA_AREAS = ("uploads", "outputs", "workspace")

#: What a schedule's definition is; the rest of its row is the scheduler's own bookkeeping.
SCHEDULE_FIELDS = (
    "id",
    "title",
    "prompt",
    "schedule_type",
    "schedule_spec",
    "timezone",
    "status",
    "context_mode",
    "assistant_id",
    "thread_id",
    "overlap_policy",
    "created_at",
    "updated_at",
    "next_run_at",
    "last_run_at",
    "synth",
    "done_when",
    "sources",
    "responsibility",
)
PROJECT_FIELDS = ("id", "name", "instructions", "presentation", "status", "created_at", "updated_at")
DOCUMENT_FIELDS = ("id", "name", "sha256", "size_bytes", "source_thread_id", "source_kind", "source_name", "created_at", "updated_at")
PREFERENCE_FIELDS = ("notification_enabled", "model_name", "mode", "reasoning_effort", "locale", "first_reply_completed", "theme_id", "first_synth_offer_answered")

#: How long an export stays once every part has been downloaded, for one that did not arrive whole.
REDOWNLOAD_SECONDS = 600

#: Every thread in one read: pages ordered by last update drop or repeat a thread that changes between them.
_ALL_THREADS = 2**31 - 1
_TEXT_MEDIA_SUFFIXES = (".md", ".json")

#: Why a file was left out, as the README says it.
_REASONS = {
    "link": "a link to somewhere else",
    "hard_link": "a second name for another file",
    "not_a_file": "not a regular file",
    "unsafe_name": "a name some computers cannot hold",
    "name_collision": "a name that differs from another only by letter case",
    "changed": "it changed while it was being copied",
    "vanished": "it was deleted while the export was prepared",
    "unreadable": "it could not be read",
    "too_large": "larger than this deployment's disk",
}


def _read_scope(app: Any) -> SimpleNamespace:
    """The request-shaped scope the shared conversation reader is given.

    The reader builds the Gateway run context, which binds session-scoped
    agent-run delegation from ``request.state``. An export runs for its person
    outside any request, so the scope carries an empty state: no delegation,
    the same as an internal caller, and no ``AttributeError`` on ``state``.
    """
    return SimpleNamespace(app=app, state=SimpleNamespace())


class ExportRefused(Exception):
    """An export that cannot be prepared; ``code`` is what the page says."""

    code = "failed"

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class ExportBusy(ExportRefused):
    code = "busy"


class ExportAccessChanged(ExportRefused):
    code = "access_changed"

    def __init__(self) -> None:
        super().__init__("Access changed. Prepare your export again.")


class NoSpace(ExportRefused):
    code = "no_space"


def _no_space() -> NoSpace:
    return NoSpace("there is not enough free space to prepare the export; ask your administrator")


def runs_in_this_process(*, multi_gateway: bool) -> bool:
    """Whether exports can run here: each is kept by the process that prepares it.

    With more than one Gateway process (a multi-Gateway profile, or
    ``GATEWAY_WORKERS`` above one), a status or download request could reach
    one that never heard of the export, and a process that starts would
    delete what another prepared.
    """
    try:
        workers = int(os.environ.get("GATEWAY_WORKERS", "1") or 1)
    except ValueError:
        workers = 1
    return not multi_gateway and workers <= 1


@cache
def release() -> str:
    """The release this Gateway runs, from the backend's own version source."""
    try:
        with (Path(__file__).resolve().parents[2] / "pyproject.toml").open("rb") as source:
            return str(tomllib.load(source)["project"]["version"])
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "unknown"


@dataclass
class Progress:
    conversations_total: int = 0
    conversations_done: int = 0
    files_total: int = 0
    files_done: int = 0
    bytes_total: int = 0
    bytes_done: int = 0


@dataclass
class ExportJob:
    """One person's export, from the request that started it until its record expires."""

    user_id: str
    directory: Path
    started_at: datetime
    state: str = "building"
    progress: Progress = field(default_factory=Progress)
    parts: list[Path] = field(default_factory=list)
    part_sizes: list[int] = field(default_factory=list)
    sent: set[int] = field(default_factory=set)
    skipped: int = 0
    error: str | None = None
    detail: str | None = None
    expires_at: datetime | None = None
    task: asyncio.Task | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    expiry: asyncio.TimerHandle | None = None
    #: Downloads of this export's parts still streaming; it never expires under one.
    streams: int = 0
    stage: str = "listing"
    native_sources: Any = field(default=None, repr=False)
    synth_threads: frozenset[str] = field(default_factory=frozenset, repr=False)
    telegram_synths: frozenset[str] = field(default_factory=frozenset, repr=False)

    def document(self) -> dict[str, Any]:
        """What the page shows: the state, how far it got, and each part to download."""
        document: dict[str, Any] = {
            "state": self.state,
            "started_at": self.started_at.isoformat(),
            "progress": vars(self.progress).copy(),
            "parts": [{"number": number, "size": size, "downloaded": number in self.sent} for number, size in enumerate(self.part_sizes, start=1)],
            "skipped": self.skipped,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
        }
        if self.error:
            document["error"] = {"code": self.error, "detail": self.detail}
        return document


@dataclass(frozen=True)
class PartDownload:
    """One part on its way out; ``AccountExportService.close_part`` ends it."""

    job: ExportJob
    number: int
    path: Path
    size: int


@dataclass(frozen=True, slots=True)
class _Found:
    """A file found under the person's own directories, as ``copy_file`` needs it; kept small, as there can be many."""

    path: str
    entry: str
    identity: tuple[int, int]
    size: int
    #: Shared by every file of one directory.
    components: tuple[tuple[Path, int, int], ...]
    #: Immutable shelf originals must still match their database content address.
    sha256: str | None = None
    native_relative: str | None = None


@dataclass
class _Plan:
    files: list[_Found] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    thread_folders: list[str] = field(default_factory=list)


def _is_link(path: Path, metadata: os.stat_result) -> bool:
    return stat.S_ISLNK(metadata.st_mode) or path.is_junction()


def _unsafe_segment(name: str) -> bool:
    """Whether a name used as one folder of the archive -- a thread id, an agent's name -- cannot be one."""
    return "/" in name or "\\" in name or unsafe_entry_parts([name], frozenset())


def _conversation_folder(thread_id: str) -> str:
    """Choose a portable archive component, including for historical database records."""
    try:
        return thread_storage_name(thread_id)
    except ValueError:
        # An older record can have a safe archive name outside the current ID grammar.
        return "~legacy-" + hashlib.sha256(thread_id.encode("utf-8")).hexdigest()


def _walk(root: Path, prefix: str, ancestors: tuple[tuple[Path, int, int], ...], plan: _Plan, seen: set[str], reserved: frozenset[str], cancel: threading.Event) -> None:
    """Every regular file under ``root`` into ``plan``, never following a link; what cannot go is named under ``skipped``.

    Something deleted while the walk runs is no longer the person's work and
    is passed over; a directory that cannot be read is named.
    """
    try:
        metadata = os.lstat(root)
    except FileNotFoundError:
        return
    except OSError:
        plan.skipped.append({"path": prefix, "reason": "unreadable"})
        return
    if _is_link(root, metadata) or not stat.S_ISDIR(metadata.st_mode):
        plan.skipped.append({"path": prefix, "reason": "link" if _is_link(root, metadata) else "not_a_file"})
        return
    pending: list[tuple[Path, list[str], tuple[tuple[Path, int, int], ...]]] = [(root, [], (*ancestors, (root, metadata.st_dev, metadata.st_ino)))]
    while pending:
        if cancel.is_set():
            raise asyncio.CancelledError
        directory, parts, components = pending.pop()
        try:
            with os.scandir(directory) as scan:
                children = sorted(scan, key=lambda child: child.name)
        except FileNotFoundError:
            continue
        except OSError:
            plan.skipped.append({"path": f"{prefix}/{'/'.join(parts)}" if parts else prefix, "reason": "unreadable"})
            continue
        subdirectories: list[tuple[Path, list[str], tuple[tuple[Path, int, int], ...]]] = []
        for child in children:
            child_parts = [*parts, child.name]
            entry = f"{prefix}/{'/'.join(child_parts)}"
            path = Path(child.path)
            try:
                child_metadata = os.lstat(path)
            except FileNotFoundError:
                continue
            except OSError:
                plan.skipped.append({"path": entry, "reason": "unreadable"})
                continue
            if _is_link(path, child_metadata):
                plan.skipped.append({"path": entry, "reason": "link"})
            elif stat.S_ISDIR(child_metadata.st_mode):
                if child.name.casefold() in reserved:
                    continue
                subdirectories.append((path, child_parts, (*components, (path, child_metadata.st_dev, child_metadata.st_ino))))
            elif not stat.S_ISREG(child_metadata.st_mode):
                plan.skipped.append({"path": entry, "reason": "not_a_file"})
            elif unsafe_entry_parts(child_parts, reserved):
                plan.skipped.append({"path": entry, "reason": "unsafe_name"})
            elif child_metadata.st_nlink != 1:
                plan.skipped.append({"path": entry, "reason": "hard_link"})
            else:
                # Two names one case-insensitive disk would make one file.
                key = unicodedata.normalize("NFC", entry).casefold()
                if key in seen:
                    plan.skipped.append({"path": entry, "reason": "name_collision"})
                    continue
                seen.add(key)
                plan.files.append(_Found(path=child.path, entry=entry, identity=(child_metadata.st_dev, child_metadata.st_ino), size=child_metadata.st_size, components=components))
        pending.extend(reversed(subdirectories))


def _disk_full(exc: BaseException) -> bool:
    """Whether the data disk filled, whichever write found it: a small entry's write surfaces as a plain ``OSError``."""
    while exc is not None:
        if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT):
            return True
        exc = exc.__cause__
    return False


def _left_out(exc: ArtifactArchiveError) -> str | None:
    """Why a file that could not be copied is left out, or ``None`` when the export itself cannot go on."""
    if exc.code != "artifact_changed":
        return None
    if _disk_full(exc):
        raise _no_space() from None
    cause = exc.__cause__
    if isinstance(cause, FileNotFoundError):
        return "vanished"
    if isinstance(cause, PermissionError):
        return "unreadable"
    return "changed"


class _Parts:
    """The archive, written as numbered ZIP parts no larger than the ceiling unless one file alone is."""

    def __init__(self, directory: Path, ceiling: int) -> None:
        self._directory = directory
        self._ceiling = ceiling
        self._archive: zipfile.ZipFile | None = None
        self._written = 0
        self.paths: list[Path] = []

    @property
    def number(self) -> int:
        return len(self.paths)

    def _room(self, size: int) -> None:
        if self._archive is not None and self._written and self._written + size > self._ceiling:
            self._close_current()
        if self._archive is None:
            path = self._directory / f"part-{len(self.paths) + 1:03d}.zip"
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            self._archive = zipfile.ZipFile(os.fdopen(descriptor, "wb"), "w", zipfile.ZIP_STORED, allowZip64=True)
            self._written = 0
            self.paths.append(path)

    def add_bytes(self, entry: str, data: bytes) -> dict[str, Any]:
        self._room(len(data))
        assert self._archive is not None
        info = zipfile.ZipInfo(entry, date_time=time.gmtime()[:6])
        info.compress_type = zipfile.ZIP_DEFLATED if entry.endswith(_TEXT_MEDIA_SUFFIXES) else zipfile.ZIP_STORED
        info.create_system = 0
        self._archive.writestr(info, data)
        self._written += len(data)
        return {"path": entry, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "part": self.number}

    def add_file(self, found: _Found, cancel: threading.Event, *, source: DescriptorSource | None = None) -> dict[str, Any]:
        self._room(found.size)
        assert self._archive is not None
        expected = {"expected_size": found.size, "expected_sha256": found.sha256} if found.sha256 is not None or source is not None else {}
        copied = copy_file(self._archive, source if source is not None else Path(found.path), found.entry, identity=found.identity, components=found.components, cancel_event=cancel, **expected)
        self._written += copied.size
        return {"path": copied.entry, "size": copied.size, "sha256": copied.sha256, "part": self.number}

    def add_last(self, entry: str, render: Callable[[int], bytes]) -> None:
        """Write the entry that names how many parts there are, rendered for the part it lands in."""
        data = render(max(self.number, 1))
        if self._archive is None or (self._written and self._written + len(data) > self._ceiling):
            data = render(self.number + 1)
        self.add_bytes(entry, data)

    def _close_current(self) -> None:
        if self._archive is not None:
            archive, self._archive = self._archive, None
            handle = archive.fp
            archive.close()
            if handle is not None:
                handle.close()

    def close(self) -> None:
        self._close_current()

    def abandon(self) -> None:
        """Let go of the open part without finishing it: the export is being thrown away."""
        if self._archive is not None:
            archive, self._archive = self._archive, None
            handle, archive.fp = archive.fp, None
            if handle is not None:
                with contextlib.suppress(OSError):
                    handle.close()


def _json(document: Any) -> bytes:
    return json.dumps(document, ensure_ascii=False, indent=2, default=str).encode("utf-8")


def _gone_already(function: Any, path: str, exc: BaseException) -> None:
    if not isinstance(exc, FileNotFoundError):
        raise exc


def _remove(path: Path) -> None:
    """Delete an export's files: a part, or a job's whole directory. What cannot be deleted now goes at the next start."""
    with contextlib.suppress(OSError):
        if path.is_dir() and not path.is_symlink():
            # A part deleted alongside, once downloaded, is no reason to stop.
            shutil.rmtree(path, onexc=_gone_already)
        else:
            path.unlink()


def _markdown_text(text: str) -> str:
    """A title or a path as plain text in Markdown: one line, its markup characters escaped."""
    flat = " ".join(str(text).split())
    return "".join(f"\\{char}" if char in "\\`*_[]<>#|!" else char for char in flat)


def _date(value: str | None) -> str:
    try:
        return datetime.fromisoformat(str(value)).astimezone(UTC).strftime("%Y-%m-%d") if value else "unknown date"
    except ValueError:
        return "unknown date"


def _size(size: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _readme(manifest: dict[str, Any], *, own_files: int, own_bytes: int, has: dict[str, bool]) -> bytes:
    """What the archive holds, for a person rather than a program: rendered from the manifest."""
    exported = datetime.fromisoformat(manifest["exported_at"]).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Your data",
        "",
        f"Exported on {exported} for {_markdown_text(manifest['person']['email'] or manifest['person']['id'])}.",
        "",
        f"This download holds your own work: {len(manifest['conversations'])} conversations and {own_files} of your files ({_size(own_bytes)}). "
        "It includes nothing from anyone else, and none of your saved passwords, keys or connection settings.",
        "",
        "If it came as more than one part, unzip every part into the same folder.",
        "`manifest.json` lists every file with its size and SHA-256 checksum, so a program can check the download is whole.",
        "",
        "## What is where",
        "",
        "- `conversations/<folder>/transcript.md` and `transcript.json`: each conversation as you saw it.",
        "- Look up the original conversation ID in manifest.json. When the archive folder has a different name, its conversation entry also gives the folder.",
        "- `conversations/<folder>/files/`: the files of that conversation, what you uploaded (`uploads`), what the assistant made (`outputs`) and its working folder (`workspace`).",
        "- `my-files/`: the files you kept across conversations.",
        "- `my-skills/`: the skills you made.",
    ]
    if has["memory"]:
        lines.append("- `memory.json`: what the assistant remembers about you.")
    elif has["memory_unreadable"]:
        lines.append('- There is no `memory.json`: what the assistant remembers about you could not be read. It is listed under "Left out".')
    else:
        lines.append("- There is no `memory.json`: this deployment keeps no memory document to download.")
    lines.append("- `scheduled-tasks.json`: your scheduled tasks." if has["schedules"] else "- There is no `scheduled-tasks.json`: scheduled tasks are not kept on this deployment.")
    lines.append("- `agents.json` and `agents/<name>/memory.json`: your custom agents and what each remembers." if has["agents"] else "- There is no `agents.json`: custom agents are turned off on this deployment.")
    if has.get("synth_memories"):
        lines.append(
            "- `synth-memories/<synth ID>/memory.json`: what you and one synth have between you, from working with it alone. It is yours, not the synth's. The file says which synth it is; if you no longer have access to it, only by its ID."
        )
    lines.append(
        "- `projects.json` and `projects/`: your active and archived project definitions, conversation membership and current document files. Deleted projects and trashed documents are excluded."
        if has["projects"]
        else "- There is no `projects.json`: projects are not kept on this deployment."
    )
    lines.append("- `preferences.json`: your saved preferences and onboarding choices." if has["preferences"] else "- There is no `preferences.json`: preferences are not kept on this deployment.")
    lines.append("- `telegram.json`: your Telegram settings, your bots and what you did from them. It holds no bot token." if has["telegram"] else "- There is no `telegram.json`: you have not used Telegram here.")
    if has.get("questions"):
        lines.append("- `service-questions.json`: the questions connected services asked you in conversations, and your answers.")
    if has.get("links"):
        lines.append("- `password-links.json`: when you were given a link to choose your password, and when it was used. It holds no link.")
    if has.get("administrator"):
        lines.append("- `administrator-role.json`: where your administrator role comes from.")
    if has.get("team_stays"):
        lines.append("- `team-stays.json` lists each team ID, when you joined and left, and your current role or the role you held when you left.")
    if has.get("synth_jobs"):
        lines.append("- `synth-jobs.json`: what each of your synths was made for, what that needs, the first message to it and what you have given it.")
    if has.get("choices"):
        lines.append("- `model-choices.json`: the AI model and thinking time you chose for conversations.")
    lines += ["", "This is a readable export, not an automatic restore format. Work changed during preparation may reflect different moments; skipped files are listed below."]
    lines += ["", "## Conversations", ""]
    if not manifest["conversations"]:
        lines.append("You have no conversations.")
    for conversation in manifest["conversations"]:
        count = conversation["message_count"]
        messages = "transcript could not be read" if count is None else f"{count} messages"
        folder = conversation.get("folder", conversation["id"])
        lines.append(f"- {_markdown_text(conversation['title'])}: {_date(conversation['created_at'])}, {messages}, in `conversations/{folder}/`")
    if manifest["folders_without_conversation"]:
        lines += ["", "These folders hold files of conversations that are no longer listed:", ""]
        lines += [f"- `conversations/{folder}/`" for folder in manifest["folders_without_conversation"]]
    lines += ["", "## Left out", ""]
    if not manifest["skipped"]:
        lines.append("Nothing was left out.")
    else:
        lines += ["These could not be included safely:", ""]
        lines += [f"- {_markdown_text(item['path'])}: {_REASONS.get(item['reason'], item['reason'])}" for item in manifest["skipped"]]
    lines += ["", "Working folders the assistant's tools keep for themselves are never included: they are not your work.", ""]
    return "\n".join(lines).encode("utf-8")


def remove_left_exports(paths: Paths) -> None:
    """Delete what a Gateway that stopped mid-export left: nothing may keep it. Never stops a Gateway from starting."""
    root = paths.exports_dir()
    try:
        if not root.is_dir() or root.is_symlink():
            return
        left = list(root.iterdir())
    except OSError as exc:
        logger.warning("Could not look for account exports an earlier Gateway left: %s", type(exc).__name__)
        return
    for child in left:
        _remove(child)
    if left:
        logger.info("Removed %d account exports an earlier Gateway left", len(left))


class AccountExportService:
    """Every person's export on this Gateway: at most one each, a few at once, none left behind."""

    def __init__(self, app: Any, *, paths: Paths, config: Callable[[], AccountExportConfig], spill_dir_name: Callable[[], str | None] = lambda: None) -> None:
        self._app = app
        self._paths = paths
        self._config = config
        self._spill_dir_name = spill_dir_name
        self._jobs: dict[str, ExportJob] = {}
        self._builders: set[asyncio.Task] = set()
        self._removals: set[asyncio.Future] = set()
        remove_left_exports(paths)

    def status(self, user_id: str) -> ExportJob | None:
        return self._jobs.get(user_id)

    def start(self, user: Any, *, native_sources=None) -> ExportJob:
        """Start the person's export, or return the one they already have."""
        user_id = str(user.id)
        if getattr(self._app.state, "storage_spaces_enabled", False) is True and native_sources is None:
            raise ExportRefused("Managed export requires current personal storage admission")
        if native_sources is not None and not files_access.bound_owner(native_sources.actor.subject_id, user_id):
            raise ExportRefused("Managed export requires its authenticated owner")
        existing = self._jobs.get(user_id)
        if existing is not None and (existing.native_sources is None) != (native_sources is None):
            self.discard(user_id)
            existing = None
        if existing is not None and existing.state in ("building", "ready"):
            return existing
        config = self._config()
        if sum(job.state == "building" for job in self._jobs.values()) >= config.max_concurrent:
            logger.info("Account export for user %s refused: busy", user_id)
            raise ExportBusy("other exports are being prepared; try again in a few minutes")
        if existing is not None:
            self.discard(user_id)
        root = self._paths.exports_dir()
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory = root / secrets.token_hex(16)
        directory.mkdir(mode=0o700)
        job = ExportJob(user_id=user_id, directory=directory, started_at=datetime.now(UTC), native_sources=native_sources)
        self._jobs[user_id] = job
        job.task = asyncio.get_running_loop().create_task(self._run(job, user, config))
        self._builders.add(job.task)
        job.task.add_done_callback(self._builders.discard)
        return job

    def discard(self, user_id: str) -> bool:
        """Stop the person's export if it is building, and delete whatever it wrote; whether there was one."""
        job = self._jobs.pop(user_id, None)
        if job is None:
            return False
        job.cancel.set()
        if job.expiry is not None:
            job.expiry.cancel()
        if job.task is not None and not job.task.done():
            job.task.cancel()
        self._remove_later(job.directory, after=job.task)
        logger.info("Account export for user %s removed (%s)", user_id, job.state)
        return True

    def owners(self) -> set[str]:
        """The people who have an export here, being prepared or ready."""
        return set(self._jobs)

    def end_for_owners(self, owners: frozenset[str]) -> dict[str, int]:
        """A refused person's export is thrown away: nobody may download it now."""
        ended = {owner: 1 for owner in owners if self.discard(owner)}
        if ended:
            logger.info("Discarded %d account exports of refused accounts", len(ended))
        return ended

    def open_part(self, user_id: str, number: int) -> PartDownload | None:
        """A part of a prepared export, now being downloaded; ``None`` when there is none. ``close_part`` ends it."""
        job = self._jobs.get(user_id)
        if job is None or job.state not in ("ready", "downloaded") or not 1 <= number <= len(job.parts):
            return None
        job.streams += 1
        if job.expiry is not None:
            job.expiry.cancel()
            job.expiry = None
        job.expires_at = None
        return PartDownload(job=job, number=number, path=job.parts[number - 1], size=job.part_sizes[number - 1])

    def close_part(self, download: PartDownload, *, complete: bool) -> None:
        """A download ended: once every part has gone out in full, the export waits only a little longer.

        A part that went out in full can still be lost on its way: the last
        bytes may sit in a socket buffer when the browser gives up, or the
        person may cancel saving it. So a part is not deleted the moment it
        is sent: it can be downloaded again until the export goes,
        ``REDOWNLOAD_SECONDS`` after its last part was downloaded.
        """
        job = download.job
        job.streams -= 1
        if self._jobs.get(job.user_id) is not job:
            # Discarded, or replaced by a newer export, while it streamed.
            return
        if complete:
            job.sent.add(download.number)
            if job.state == "ready" and len(job.sent) == len(job.parts):
                job.state = "downloaded"
                logger.info("Account export for user %s downloaded in full", job.user_id)
        if job.streams == 0:
            idle = self._config().expires_after_seconds
            self._arm_expiry(job, min(REDOWNLOAD_SECONDS, idle) if job.state == "downloaded" else idle)

    async def close(self) -> None:
        for user_id in list(self._jobs):
            self.discard(user_id)

        async def drain_builders():
            if self._builders:
                await asyncio.gather(*list(self._builders), return_exceptions=True)

        try:
            await await_drained(drain_builders())
        finally:
            await await_drained(self.settled())

    async def settled(self) -> None:
        """Wait for the deletions already started."""
        while self._removals:
            await asyncio.wait(list(self._removals), timeout=10)

    def _remove_later(self, path: Path, *, after: asyncio.Task | None = None) -> None:
        async def remove():
            if after is not None and not after.done():
                # The builder drains any worker thread still writing to this directory.
                await asyncio.wait({after})
            await asyncio.to_thread(_remove, path)

        removal = asyncio.create_task(remove())
        self._removals.add(removal)
        removal.add_done_callback(self._removals.discard)

    def _arm_expiry(self, job: ExportJob, seconds: float) -> None:
        if job.expiry is not None:
            job.expiry.cancel()
        job.expires_at = datetime.now(UTC) + timedelta(seconds=seconds)
        job.expiry = asyncio.get_running_loop().call_later(seconds, self._expire, job)

    async def _off_loop(self, job: ExportJob, function: Callable[..., Any], *args: Any) -> Any:
        """Blocking work on a worker thread; a cancelled export waits for it to stop (``job.cancel``) before going on."""
        work = asyncio.ensure_future(asyncio.to_thread(function, *args))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            job.cancel.set()
            while not work.done():
                try:
                    await asyncio.wait([work])
                except asyncio.CancelledError:
                    continue
            if not work.cancelled():
                work.exception()
            raise

    async def _run(self, job: ExportJob, user: Any, config: AccountExportConfig) -> None:
        started = time.monotonic()
        try:
            if job.native_sources is None:
                await self._build(job, user, config)
            else:
                from deerflow.spaces.facade import storage_actor_scope

                with storage_actor_scope(job.native_sources.actor):
                    await job.native_sources.refresh()
                    await self._build(job, user, config)
                    await self.validate_job(job)
            await self._validate_synth_access(job)
        except ExportRefused as exc:
            self._settle_failure(job, exc.code, exc.detail, config)
            logger.info("Account export for user %s refused while %s: %s", job.user_id, job.stage, exc.code)
            return
        except Exception as exc:  # noqa: BLE001 - the page must hear that it failed; the message may name a file, so only its type is logged
            if _disk_full(exc):
                self._settle_failure(job, NoSpace.code, _no_space().detail, config)
                logger.info("Account export for user %s refused while %s: %s", job.user_id, job.stage, NoSpace.code)
                return
            self._settle_failure(job, "failed", "the export could not be prepared; try again", config)
            logger.warning("Account export for user %s failed while %s: %s", job.user_id, job.stage, type(exc).__name__)
            return
        if self._jobs.get(job.user_id) is not job or job.cancel.is_set():
            raise asyncio.CancelledError
        job.state = "ready"
        self._arm_expiry(job, config.expires_after_seconds)
        progress = job.progress
        logger.info(
            "Account export for user %s ready in %.1f s: %d conversations, %d files, %d bytes, %d parts, %d left out",
            job.user_id,
            time.monotonic() - started,
            progress.conversations_done,
            progress.files_done,
            sum(job.part_sizes),
            len(job.parts),
            job.skipped,
        )

    def _settle_failure(self, job: ExportJob, code: str, detail: str, config: AccountExportConfig) -> None:
        try:
            job.state, job.error, job.detail = "failed", code, detail
            job.parts, job.part_sizes = [], []
            self._remove_later(job.directory)
            # The page reads the failure once; the record goes when an export would have.
            self._arm_expiry(job, config.expires_after_seconds)
        except Exception as exc:  # noqa: BLE001 - never let clean-up surface the export's own error, which may name a file
            logger.warning("Account export for user %s could not be cleaned up: %s", job.user_id, type(exc).__name__)

    def _expire(self, job: ExportJob) -> None:
        if self._jobs.get(job.user_id) is job and job.streams == 0:
            if job.state == "ready":
                logger.info("Account export for user %s expired before it was downloaded in full", job.user_id)
            elif job.state == "downloaded":
                logger.info("Account export for user %s deleted after its download", job.user_id)
            self.discard(job.user_id)

    def _others_to_write(self, job: ExportJob) -> int:
        """What the other exports being prepared still have to write to the same disk."""
        return sum(max(other.progress.bytes_total - other.progress.bytes_done, 0) for other in self._jobs.values() if other is not job and other.state == "building")

    async def validate_job(self, job):
        """Recheck the exact retained job and its native authority before release."""
        from app.gateway.chat_files import files_unavailable
        from deerflow.spaces.facade import storage_actor_scope

        def current():
            if self._jobs.get(job.user_id) is not job or job.cancel.is_set():
                raise files_unavailable("admission-failed")
            enabled = getattr(self._app.state, "storage_spaces_enabled", False) is True
            if enabled != (job.native_sources is not None):
                raise files_unavailable("space-unverified")

        current()
        if job.native_sources is not None:
            with storage_actor_scope(job.native_sources.actor):
                await job.native_sources.refresh()
            current()

    async def _validate_synth_access(self, job: ExportJob) -> None:
        threads, telegram = job.synth_threads, job.telegram_synths
        if threads:
            authority = getattr(self._app.state, "agent_conversations", None)
            if not isinstance(authority, AgentConversations):
                raise ExportAccessChanged()
            for batch in batched(threads, 500):
                if await authority.open_threads(job.user_id, batch) != set(batch):
                    raise ExportAccessChanged()
        if telegram:
            from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
            from app.gateway.storage_spaces import human_lookup
            from deerflow.persistence.engine import get_session_factory
            from deerflow.spaces.contract import PrincipalRef

            sessions = get_session_factory()
            if sessions is None:
                raise ExportAccessChanged()
            async with sessions() as session:
                actor = PrincipalRef("human", job.user_id)
                if await human_lookup(SQLiteUserRepository(sessions))(actor, session=session) is None or await _telegram_synths(session, job.user_id, telegram) != telegram:
                    raise ExportAccessChanged()

    async def retain_synth_access(self, job: ExportJob) -> bool:
        """Discard the exact export if the caller lost access to any included synth content."""
        try:
            await self._validate_synth_access(job)
        except ExportAccessChanged:
            if self.status(job.user_id) is job:
                self.discard(job.user_id)
            return False
        return self.status(job.user_id) is job and not job.cancel.is_set()

    async def validate_download(self, job: ExportJob) -> None:
        await self.validate_job(job)
        if not await self.retain_synth_access(job):
            raise ExportAccessChanged()

    def _fit(self, job: ExportJob, plan: _Plan, config: AccountExportConfig, others_to_write: int) -> None:
        """Leave out what can never fit, and refuse an export the disk has no room for now."""
        usage = shutil.disk_usage(job.directory)
        # Larger than the whole disk (a sparse file, say): no administrator can make room for it.
        too_large = [found for found in plan.files if found.size > usage.total - config.min_free_bytes]
        if too_large:
            plan.files = [found for found in plan.files if found.size <= usage.total - config.min_free_bytes]
            plan.skipped += [{"path": found.entry, "reason": "too_large"} for found in too_large]
        if sum(found.size for found in plan.files) > usage.free - others_to_write - config.min_free_bytes:
            raise _no_space()

    def _check_room(self, job: ExportJob, size: int, config: AccountExportConfig, others_to_write: int) -> None:
        if size > shutil.disk_usage(job.directory).free - others_to_write - config.min_free_bytes:
            raise _no_space()

    @staticmethod
    def _directory_chain(directories: Iterable[Path]) -> tuple[tuple[Path, int, int], ...] | None:
        """Each directory's identity, or ``None`` when one is missing, unreadable, a link or not a directory."""
        chain = []
        for directory in directories:
            try:
                metadata = os.lstat(directory)
            except OSError:
                return None
            if _is_link(directory, metadata) or not stat.S_ISDIR(metadata.st_mode):
                return None
            chain.append((directory, metadata.st_dev, metadata.st_ino))
        return tuple(chain)

    def _plan(self, user_id: str, cancel: threading.Event) -> _Plan:
        """Every file of the person's to archive, found under their own user directory and nowhere else."""
        plan = _Plan()
        seen: set[str] = set()
        spill = self._spill_dir_name()
        reserved = reserved_dir_names({MCP_INTERNAL_DIRNAME, *([spill] if spill else [])})
        user_dir = self._paths.user_dir(user_id)
        home = self._directory_chain([user_dir])
        if home is None:
            return plan
        threads = user_dir / "threads"
        if self._directory_chain([threads]) is not None:
            try:
                with os.scandir(threads) as scan:
                    listed = sorted((entry.name, entry.is_symlink() or entry.is_junction()) for entry in scan if entry.is_dir(follow_symlinks=True))
            except OSError:
                listed = []
                plan.skipped.append({"path": "conversations", "reason": "unreadable"})
            for storage_name, linked in listed:
                try:
                    thread_id = thread_id_from_storage_name(storage_name)
                except ValueError:
                    plan.skipped.append({"path": f"conversations/{storage_name}", "reason": "unsafe_name"})
                    continue
                if linked:
                    plan.skipped.append({"path": f"conversations/{storage_name}", "reason": "link"})
                    continue
                thread_dir = threads / storage_name
                user_data = thread_dir / "user-data"
                chain = self._directory_chain([user_dir, threads, thread_dir, user_data])
                if chain is None:
                    if user_data.is_symlink() or user_data.is_junction():
                        plan.skipped.append({"path": f"conversations/{storage_name}/files", "reason": "link"})
                    continue
                plan.thread_folders.append(thread_id)
                for area in USER_DATA_AREAS:
                    _walk(user_data / area, f"conversations/{storage_name}/files/{area}", chain, plan, seen, reserved, cancel)
        _walk(self._paths.user_files_dir(user_id), "my-files", home, plan, seen, reserved, cancel)
        skills = self._paths.user_custom_skills_dir(user_id)
        skills_chain = self._directory_chain([user_dir, *reversed([parent for parent in skills.parents if parent.is_relative_to(user_dir) and parent != user_dir])])
        if skills_chain is not None:
            _walk(skills, "my-skills", skills_chain, plan, seen, reserved, cancel)
        return plan

    async def _conversations(self, user_id: str) -> list[dict[str, Any]]:
        """Every thread the store records under this person's own id, and no other."""
        records: dict[str, dict[str, Any]] = {}
        for record in await self._app.state.thread_store.search(limit=_ALL_THREADS, offset=0, user_id=user_id):
            records.setdefault(str(record["thread_id"]), record)
        return list(records.values())

    async def _projects(self, user_id: str) -> list[dict[str, Any]] | None:
        """Owned active/archived definitions and live shelf rows, independent of filesystem existence.

        Like conversations, this is a best-effort read during a live account,
        not a transaction spanning every data source and the filesystem.
        """
        projects = getattr(self._app.state, "project_repo", None)
        if projects is None:
            return None
        documents = getattr(self._app.state, "project_document_repo", None)
        if documents is None:
            raise RuntimeError("Project document persistence is unavailable")
        rows = await projects.list(user_id=user_id)
        return [{**row, "documents": await documents.list_active(row["id"], limit=_ALL_THREADS, offset=0, user_id=user_id)} for row in rows]

    @staticmethod
    def _project_file(root: Path, relative: list[str], entry: str, plan: _Plan, seen: set[str], *, optional: bool = False, size: int | None = None, sha256: str | None = None) -> None:
        """Vet one row-referenced file lexically; preserve every ancestor for the safe descriptor copy."""
        components = []
        directory = root
        try:
            for part in [None, *relative[:-1]]:
                if part is not None:
                    directory /= part
                metadata = os.lstat(directory)
                if _is_link(directory, metadata) or not stat.S_ISDIR(metadata.st_mode):
                    plan.skipped.append({"path": entry, "reason": "link" if _is_link(directory, metadata) else "not_a_file"})
                    return
                components.append((directory, metadata.st_dev, metadata.st_ino))
            path = directory / relative[-1]
            metadata = os.lstat(path)
        except FileNotFoundError:
            if not optional:
                plan.skipped.append({"path": entry, "reason": "vanished"})
            return
        except OSError:
            plan.skipped.append({"path": entry, "reason": "unreadable"})
            return
        if _is_link(path, metadata):
            reason = "link"
        elif not stat.S_ISREG(metadata.st_mode):
            reason = "not_a_file"
        elif metadata.st_nlink != 1:
            reason = "hard_link"
        elif size is not None and metadata.st_size != size:
            reason = "changed"
        else:
            key = unicodedata.normalize("NFC", entry).casefold()
            if key not in seen:
                seen.add(key)
                plan.files.append(_Found(str(path), entry, (metadata.st_dev, metadata.st_ino), metadata.st_size, tuple(components), sha256))
                return
            reason = "name_collision"
        plan.skipped.append({"path": entry, "reason": reason})

    def _plan_projects(self, user_id: str, projects: list[dict[str, Any]], plan: _Plan, cancel: threading.Event, *, native=None) -> None:
        """Only live row-referenced originals and converted Markdown; never scan trash or orphan storage."""
        seen: set[str] = set()
        root = self._paths.user_dir(user_id)
        for project in projects:
            for document in project["documents"]:
                if cancel.is_set():
                    raise asyncio.CancelledError
                prefix = f"projects/{project['id']}/documents/{document['id']}"
                names = [project["id"], document["id"], document["name"]]
                relative = document["stored_relpath"].split("/")
                if any(not name or _unsafe_segment(name) for name in [*names, *relative]):
                    plan.skipped.append({"path": prefix, "reason": "unsafe_name"})
                    continue
                # Restore may retain an OLD project's namespace. Bind it to
                # this document's content address, within the owner's root.
                if len(relative) != 5 or relative[1:] != ["documents", document["sha256"][:2], document["sha256"], document["id"]]:
                    plan.skipped.append({"path": prefix, "reason": "unsafe_name"})
                    continue

                def add_file(relative, entry, **expected):
                    if native is None:
                        self._project_file(root, relative, entry, plan, seen, **expected)
                    else:
                        native.project_file("/".join(relative), entry, plan, seen, **expected)

                add_file(["projects", *relative, "original", document["name"]], f"{prefix}/original/{document['name']}", size=document["size_bytes"], sha256=document["sha256"])
                add_file(["projects", *relative, "derived", "converted.md"], f"{prefix}/derived/converted.md", optional=True)

    @staticmethod
    def _project_definitions(projects: list[dict[str, Any]], records: list[dict[str, Any]], written: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Publish user data fields and successful archive paths, never private storage locations."""
        membership: dict[str, list[str]] = {}
        files: dict[tuple[str, str], list[str]] = {}
        for record in records:
            project_id = (record.get("metadata") or {}).get("deerflow_project_id")
            if project_id:
                membership.setdefault(project_id, []).append(str(record["thread_id"]))
        for entry in written:
            parts = entry["path"].split("/")
            if len(parts) >= 6 and parts[0] == "projects" and parts[2] == "documents":
                files.setdefault((parts[1], parts[3]), []).append(entry["path"])
        return [
            {
                **{key: row[key] for key in PROJECT_FIELDS},
                "conversation_ids": membership.get(row["id"], []),
                "documents": [{**{key: doc[key] for key in DOCUMENT_FIELDS}, "files": files.get((row["id"], doc["id"]), [])} for doc in row["documents"]],
            }
            for row in projects
        ]

    async def _schedules(self, user_id: str) -> list[dict[str, Any]] | None:
        repo = getattr(self._app.state, "scheduled_task_repo", None)
        if repo is None:
            return None
        rows = await repo.list_by_user_with_synths(user_id)
        return [{key: row.get(key) for key in SCHEDULE_FIELDS if key in row} for row in rows]

    @staticmethod
    async def _memory(user_id: str, agent_name: str | None, skipped: list[dict[str, str]]) -> tuple[dict[str, Any] | None, bool]:
        """A memory document and whether reading it failed; one that cannot be read is named, and the rest still exports.

        No document and no failure: the memory backend keeps none.
        """
        try:
            return await memory_export_document(user_id, agent_name=agent_name), False
        except Exception:  # noqa: BLE001 - a corrupt memory must not keep the person's other work from them
            skipped.append({"path": f"agents/{agent_name}/memory.json" if agent_name else "memory.json", "reason": "unreadable"})
            return None, True

    @staticmethod
    async def _synth_memories(user_id: str, skipped: list[dict[str, str]]) -> list[dict[str, Any]]:
        """What the person has with each synth; one that cannot be read is named by the synth's id, and the rest still exports."""
        from deerflow.agents.memory import reach

        try:
            synth_ids = await reach.synths_with(user_id)
        except Exception:  # noqa: BLE001 - as in ``_memory``; which there are is not known
            skipped.append({"path": SYNTH_MEMORIES, "reason": "unreadable"})
            return []
        found = []
        for synth_id in synth_ids:
            try:
                found.append(await synth_memory_export_document(user_id, synth_id))
            except Exception:  # noqa: BLE001 - as in ``_memory``
                skipped.append({"path": f"{SYNTH_MEMORIES}/{synth_id}/memory.json", "reason": "unreadable"})
        return [document for document in found if document is not None]

    async def _conversation(self, job: ExportJob, parts: _Parts, record: dict[str, Any], exported_at: datetime, written: list[dict[str, Any]], skipped: list[dict[str, str]]) -> dict[str, Any] | None:
        """Write one conversation's transcripts; its manifest entry, or ``None`` when its id cannot name a folder."""
        thread_id = str(record["thread_id"])
        if _unsafe_segment(thread_id):
            skipped.append({"path": f"conversations/{thread_id}", "reason": "unsafe_name"})
            return None
        entry = {
            "id": thread_id,
            "title": str(record.get("display_name") or "Untitled"),
            "created_at": record.get("created_at") or None,
            "updated_at": record.get("updated_at") or None,
            "message_count": None,
            "transcripts": [],
        }
        folder = _conversation_folder(thread_id)
        if folder != thread_id:
            entry["folder"] = folder
        try:
            conversation = await transcript.read_conversation(_read_scope(self._app), thread_id, record, user_id=job.user_id)
        except Exception:  # noqa: BLE001 - one conversation that cannot be read must not keep the rest from the person
            logger.warning("account export: conversation %s could not be read; its transcript is skipped", thread_id, exc_info=True)
            skipped.append({"path": f"conversations/{folder}/transcript", "reason": "unreadable"})
            return entry
        if conversation is not None:
            entry["title"], entry["created_at"] = conversation.title, conversation.created_at
        messages = conversation.messages if conversation is not None else []
        markdown = transcript.transcript_markdown(title=entry["title"], created_at=entry["created_at"], messages=messages, exported_at=exported_at)
        document = transcript.transcript_json(title=entry["title"], thread_id=thread_id, created_at=entry["created_at"], messages=messages, exported_at=exported_at)
        entry["transcripts"] = [f"conversations/{folder}/transcript.md", f"conversations/{folder}/transcript.json"]
        written.append(await self._off_loop(job, parts.add_bytes, entry["transcripts"][0], markdown.encode("utf-8")))
        written.append(await self._off_loop(job, parts.add_bytes, entry["transcripts"][1], document.encode("utf-8")))
        entry["message_count"] = len(json.loads(document)["messages"])
        return entry

    async def _build(self, job: ExportJob, user: Any, config: AccountExportConfig) -> None:
        user_id = job.user_id
        progress = job.progress
        records = await self._conversations(user_id)
        authority = getattr(self._app.state, "agent_conversations", None)
        if isinstance(authority, AgentConversations):
            synth_threads = set()
            for threads in batched((str(record["thread_id"]) for record in records), 500):
                synth_threads.update(await authority.bindings(threads))
            job.synth_threads = frozenset(synth_threads)
        projects = await self._projects(user_id)
        job.stage = "finding files"
        native = None
        if job.native_sources is None:
            plan = await self._off_loop(job, self._plan, user_id, job.cancel)
        else:
            from app.gateway.native_account_export import NativeAccountFiles

            await self.validate_job(job)
            native = NativeAccountFiles(job.native_sources, self._spill_dir_name())
            ordinary = [record for record in records if str(record["thread_id"]) not in job.synth_threads]
            plan = await self._off_loop(job, native.plan, ordinary, job.cancel)
            # Skills have independent storage; no legacy chat directory is required.
            skills = self._paths.user_custom_skills_dir(user_id)
            user_root = self._paths.user_dir(user_id)
            parents = [parent for parent in skills.parents if parent.is_relative_to(user_root) and parent != user_root]
            chain = await self._off_loop(job, self._directory_chain, [user_root, *reversed(parents)])
            if chain is not None:
                await self._off_loop(job, _walk, skills, "my-skills", chain, plan, set(), native.reserved, job.cancel)
        if projects is not None:
            if native is None:
                await self._off_loop(job, self._plan_projects, user_id, projects, plan, job.cancel)
            else:
                from functools import partial

                await self._off_loop(job, partial(self._plan_projects, native=native), user_id, projects, plan, job.cancel)
        await self._off_loop(job, self._fit, job, plan, config, self._others_to_write(job))
        progress.conversations_total = len(records)
        progress.files_total = len(plan.files)
        progress.bytes_total = sum(found.size for found in plan.files)
        logger.info("Account export for user %s started: %d conversations, %d files, %d bytes", user_id, progress.conversations_total, progress.files_total, progress.bytes_total)

        exported_at = datetime.now(UTC)
        parts = _Parts(job.directory, config.part_bytes)
        written: list[dict[str, Any]] = []
        conversations: list[dict[str, Any]] = []
        skipped = plan.skipped
        try:
            job.stage = "writing transcripts"
            for record in records:
                entry = await self._conversation(job, parts, record, exported_at, written, skipped)
                if entry is not None:
                    conversations.append(entry)
                progress.conversations_done += 1

            job.stage = "copying files"
            own_files = own_bytes = 0
            # Each file's plan entry goes as it is copied: a large account holds many.
            plan.files.reverse()
            while plan.files:
                found = plan.files.pop()
                if job.cancel.is_set():
                    raise asyncio.CancelledError
                await self._off_loop(job, self._check_room, job, found.size, config, self._others_to_write(job))
                if found.native_relative is not None:
                    # Authority/root failures must never become file-level skips.
                    await self.validate_job(job)
                try:
                    if found.native_relative is None:
                        copied = await self._off_loop(job, parts.add_file, found, job.cancel)
                    else:
                        from functools import partial

                        def file_error(_exc):
                            return ArtifactArchiveError("A planned export file changed or became unreadable", code="artifact_changed")

                        async with job.native_sources.open_file(found.native_relative, file_error=file_error) as source:
                            copied = await self._off_loop(job, partial(parts.add_file, source=source), found, job.cancel)
                except ArtifactArchiveError as exc:
                    reason = _left_out(exc)
                    if reason is None:
                        raise
                    skipped.append({"path": found.entry, "reason": reason})
                else:
                    written.append(copied)
                    own_files += 1
                    own_bytes += copied["size"]
                progress.files_done += 1
                progress.bytes_done += found.size

            job.stage = "writing definitions"
            if projects is not None:
                written.append(await self._off_loop(job, parts.add_bytes, "projects.json", _json(self._project_definitions(projects, records, written))))
            preferences = await preferences_export_document(user_id)
            if preferences is not None:
                written.append(await self._off_loop(job, parts.add_bytes, "preferences.json", _json(preferences)))
            telegram = await telegram_export_document(user_id)
            if telegram is not None:
                job.telegram_synths = frozenset(bot["agent_ref"] for bot in telegram["bots"] if bot.get("agent_kind") == "instance" and bot.get("agent_ref")) | frozenset(
                    act["instance_id"] for act in telegram["acts"] if act.get("instance_id")
                )
                written.append(await self._off_loop(job, parts.add_bytes, "telegram.json", _json(telegram)))
            questions = await service_questions_export_document(user_id)
            if questions is not None:
                written.append(await self._off_loop(job, parts.add_bytes, "service-questions.json", _json(questions)))
            links = await password_links_export_document(user_id)
            if links is not None:
                written.append(await self._off_loop(job, parts.add_bytes, "password-links.json", _json(links)))
            administrator = await administrator_sources_export_document(user_id)
            if administrator is not None:
                written.append(await self._off_loop(job, parts.add_bytes, "administrator-role.json", _json(administrator)))
            team_stays = await team_stays_export_document(user_id)
            if team_stays is not None:
                written.append(await self._off_loop(job, parts.add_bytes, "team-stays.json", _json(team_stays)))
            synth_jobs = await synth_jobs_export_document(user_id)
            if synth_jobs is not None:
                # Downloaded only while the person still has access to each synth it names.
                job.telegram_synths |= {row["synth_id"] for row in synth_jobs}
                written.append(await self._off_loop(job, parts.add_bytes, "synth-jobs.json", _json(synth_jobs)))
            choices = await model_choices_export_document(user_id)
            if choices is not None:
                written.append(await self._off_loop(job, parts.add_bytes, "model-choices.json", _json(choices)))
            memory, memory_unreadable = await self._memory(user_id, None, skipped)
            if memory is not None:
                written.append(await self._off_loop(job, parts.add_bytes, "memory.json", _json(memory)))
            schedules = await self._schedules(user_id)
            if schedules is not None:
                written.append(await self._off_loop(job, parts.add_bytes, "scheduled-tasks.json", _json(schedules)))
            agents = await self._off_loop(job, owned_agent_documents, user_id)
            if agents is not None:
                written.append(await self._off_loop(job, parts.add_bytes, "agents.json", _json(agents)))
            names = [str(agent.get("name") or "") for agent in agents or ()]
            if memory is not None:
                try:
                    names.extend(await _agents_with_memories(user_id))
                except Exception:  # noqa: BLE001 -- the rest of the download is still theirs
                    skipped.append({"path": "agents/*/memory.json", "reason": "unreadable"})
            for name in dict.fromkeys(names):
                if not name or _unsafe_segment(name):
                    continue
                remembered, _ = await self._memory(user_id, name, skipped)
                if remembered is not None:
                    written.append(await self._off_loop(job, parts.add_bytes, f"agents/{name}/memory.json", _json(remembered)))
            synth_memories = await self._synth_memories(user_id, skipped)
            for remembered in synth_memories:
                if "synth_name" in remembered:
                    # As with ``synth_jobs``: downloaded only while they still have access to a synth that is named.
                    job.telegram_synths |= {remembered["synth_id"]}
                written.append(await self._off_loop(job, parts.add_bytes, f"{SYNTH_MEMORIES}/{remembered['synth_id']}/memory.json", _json(remembered)))

            job.stage = "writing the manifest"
            listed = {conversation["id"] for conversation in conversations}
            person = {"id": user_id, "email": str(getattr(user, "email", "") or "")}
            if display_name := getattr(user, "display_name", None):
                person["name"] = display_name
                person["display_name_search"] = user.display_name_search
            manifest: dict[str, Any] = {
                "format": FORMAT,
                "version": FORMAT_VERSION,
                "exported_at": exported_at.isoformat(),
                "release": release(),
                "person": person,
                "conversations": conversations,
                "folders_without_conversation": [_conversation_folder(tid) for tid in plan.thread_folders if tid not in listed],
                "files": written,
                "skipped": skipped,
                "parts": None,
                "totals": None,
            }
            readme = _readme(
                manifest,
                own_files=own_files,
                own_bytes=own_bytes,
                has={
                    "memory": memory is not None,
                    "memory_unreadable": memory_unreadable,
                    "schedules": schedules is not None,
                    "agents": agents is not None,
                    "synth_memories": bool(synth_memories),
                    "projects": projects is not None,
                    "preferences": preferences is not None,
                    "telegram": telegram is not None,
                    "questions": questions is not None,
                    "links": links is not None,
                    "administrator": administrator is not None,
                    "team_stays": team_stays is not None,
                    "synth_jobs": synth_jobs is not None,
                    "choices": choices is not None,
                },
            )
            written.append(await self._off_loop(job, parts.add_bytes, README_NAME, readme))
            manifest["totals"] = {"conversations": len(conversations), "files": len(written), "bytes": sum(item["size"] for item in written), "skipped": len(skipped)}
            # Last, in the last part, so it can say how many there are.
            # Compact: for a program, and one line per file of a large account.
            await self._off_loop(job, parts.add_last, MANIFEST_NAME, lambda count: json.dumps({**manifest, "parts": count}, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8"))
            await self._off_loop(job, parts.close)
        except BaseException:
            await await_drained(self._off_loop(job, parts.abandon))
            raise
        job.parts = list(parts.paths)
        job.part_sizes = await self._off_loop(job, lambda: [path.stat().st_size for path in job.parts])
        job.skipped = len(skipped)
