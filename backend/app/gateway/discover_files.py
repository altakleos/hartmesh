"""Search current file names under each ordinary reader, without trusting save records."""

import os
from hashlib import sha256
from stat import S_ISREG

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased

from app.gateway import discover_file_entries as entries
from app.gateway.agent_conversations import offers_synths, synth_reads_allowed
from app.gateway.conversation_file_home import _shown
from app.gateway.conversation_file_import import _output_relative, admit_presented_source, conversation_scope, receipt_paths, require_scope
from app.gateway.conversation_pages import limits
from app.gateway.deps import get_thread_store
from app.gateway.routers.agent_instances import _service
from app.gateway.routers.spaces import _ERRORS, _actor
from app.gateway.storage_spaces import supports_storage_credentials
from app.gateway.synth_files import open_area, pinned_file
from deerflow.access import conversations, files, synths
from deerflow.access import tasks as task_access
from deerflow.agent_instances import areas
from deerflow.agent_instances.contract import AgentDenied, Refusal
from deerflow.files.store import StoreError, selected_revision
from deerflow.persistence.agent_instances.model import AgentConversationRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow as Synth
from deerflow.persistence.agent_instances.work import AgentWorkRow as Work
from deerflow.persistence.models.run_event import RunEventRow as Event
from deerflow.persistence.projects.model import ProjectRow
from deerflow.persistence.run.model import RunRow as Run
from deerflow.persistence.thread_meta.base import THREAD_ARCHIVED_METADATA_KEY
from deerflow.persistence.thread_meta.model import ThreadMetaRow as Chat
from deerflow.persistence.thread_meta.sql import ThreadMetaRepository
from deerflow.spaces.filesystem import UnsafeSpacePath
from deerflow.utils.file_io import await_drained, run_file_io

# Protect the 16 KiB outer cursor even with two IDs per observation.
_PROGRESS_PAGE = 16


async def _sources(request, store):
    auth = request.state.auth
    reader = str(auth.require_user().id)
    if getattr(request.app.state, "storage_spaces_enabled", False) and not supports_storage_credentials(request):
        return
    synths_enabled = synth_reads_allowed(request)
    if synths_enabled:
        try:
            service = await _service(request)
            actor = await _actor(request)
            await service._human(actor)
            synths_enabled = files.bound_owner(actor.subject_id, reader)
        except AgentDenied:
            synths_enabled = False
        except HTTPException as error:
            if error.status_code not in (403, 501):
                raise
            synths_enabled = False
    agents = synths_enabled and auth.has_permission("agents", "read")
    if auth.has_permission("threads", "read"):
        yield "personal", None
        yield "shared", None
        binding = aliased(AgentConversationRow)
        bound_allowed = synths_enabled and offers_synths(request) and store.instance_authority is request.app.state.agent_conversations
        chats = select(Chat.thread_id, binding.instance_id).outerjoin(binding, binding.thread_id == Chat.thread_id).where(await store._scope(reader, include_synths=bound_allowed), store._flag(None, "deerflow_sidecar", None) == 0)
        if not bound_allowed:
            chats = chats.where(binding.thread_id.is_(None))
        if auth.has_permission("runs", "read"):
            # Presentations are a discovery path of their own. Scope the run and
            # its receipt before the batch cut. Read only that path, never its siblings.
            bound = binding.thread_id.is_not(None)
            delivered = select(Event.id).where(Event.thread_id == Run.thread_id, Event.run_id == Run.run_id, Event.event_type == "run.delivery", or_(bound, conversations.owned_by(Event, reader))).correlate_except(Event).exists()
            deliveries = chats.join(Run, Run.thread_id == Chat.thread_id).where(or_(bound, conversations.requested_by(Run, reader)), Run.status.in_(("success", "error", "timeout", "interrupted")), Run.operation_kind == "run", delivered)
            yield "presented", deliveries.with_only_columns(Run.run_id, Chat.thread_id, maintain_column_froms=True)
        ordinary = chats.with_only_columns(Chat.thread_id, maintain_column_froms=True).where(binding.thread_id.is_(None))
        yield "upload", ordinary
        if auth.has_permission("projects", "read"):
            # Only a project's live member list browses unpresented outputs.
            yield "output", ordinary.join(ProjectRow, Chat.project_id == ProjectRow.id).where(conversations.owned_by(ProjectRow, reader), store._flag(None, THREAD_ARCHIVED_METADATA_KEY, None) == 0)
        if agents and bound_allowed:
            yield areas.CONVERSATION, chats.where(binding.thread_id.is_not(None))
    if agents:
        visible = select(Synth.id).where(Synth.status.in_(("active", "suspended")), synths.has_access(reader))
        yield areas.LIBRARY, visible
        yield areas.BEFORE_UPGRADE, visible.where(synths.owned_by(Synth, reader))
        yield areas.ASSIGNMENT, select(Work.id, Work.instance_id).join(Synth, Synth.id == Work.instance_id).where(Synth.status.in_(("active", "suspended")), task_access.reads(reader))


async def _batch(store, query, last, maximum):
    key = query.selected_columns[0]
    async with store._sf() as session:
        rows = await session.execute(query.where(key > last).order_by(key).limit(maximum))
        return [list(row) for row in rows]


async def _presented(request, row, terms, visit):
    run, thread = row
    scope = await conversation_scope(request, thread)
    await admit_presented_source(request, thread, scope)
    for path in await receipt_paths(request, thread, run, scope):
        if not entries.matches_name(path, terms):
            continue
        try:
            if scope[0] == "agent":
                area, relative = await _shown(request, thread, path)
                async with pinned_file(area, relative) as pinned:
                    stat = await await_drained(run_file_io(os.fstat, pinned.descriptor))
                identity = [scope[1], area.inside(relative)]
            else:
                relative = _output_relative(path)
                if relative is None:
                    continue
                stat = await entries.output_stat(request, thread, relative)
                identity = [thread, path]
            if S_ISREG(stat.st_mode):
                visit(path, stat.st_mtime, selected_revision(relative, stat), identity)
        except (FileNotFoundError, StoreError, UnsafeSpacePath):
            continue
        except Refusal as error:
            if error.status != 404:
                raise
        except HTTPException as error:
            if error.status_code != 404:
                raise
    await require_scope(request, thread, scope)
    return True


async def _scan(request, source, row, terms, visit):
    if source == "personal":
        return await entries.personal(request, terms, visit)
    if source == "shared":
        return await entries.shared(request, terms, visit)
    if source == "presented":
        return await _presented(request, row, terms, visit)
    if source in ("upload", "output"):
        scope = await conversation_scope(request, row[0])
        if scope[0] != "ordinary":
            return False
        browse = entries.uploads if source == "upload" else entries.outputs
        complete = await browse(request, row[0], terms, visit)
        await require_scope(request, row[0], scope)
        return complete
    area = await open_area(request, row[-1], source, row[0] if len(row) == 2 else None)
    return await entries.home_files(area, terms, visit)


def _item(source, row, path, modified, revision):
    result = dict(source=source, name=path.rsplit("/", 1)[-1], path=path, modified=modified)
    if source == "presented":
        return dict(**result, thread_id=row[1], run_id=row[0])
    result["revision"] = revision
    if source in ("upload", "output"):
        result["thread_id"] = row[0]
    elif row:
        result["instance_id"] = row[-1]
        if source == areas.CONVERSATION:
            result["thread_id"] = row[0]
        if source == areas.ASSIGNMENT:
            result["work_id"] = row[0]
    return result


def _key(source, row, path, modified, identity=None):
    if identity is None:
        if source == "output":
            identity = [row[0], "/mnt/user-data/outputs/" + path]
        elif source in (areas.LIBRARY, areas.CONVERSATION, areas.ASSIGNMENT, areas.BEFORE_UPGRADE):
            identity = [row[-1], areas.root_of(source, row[0] if len(row) == 2 else None) + "/" + path]
        else:
            identity = [source, *row, path]
    return [-modified, sha256("\0".join(identity).encode()).hexdigest()]


class _Ranking:
    """Keep a page and a spare. Distinct presentations can name the same entry."""

    def __init__(self, cursor, limit, budget):
        self.limit = limit
        self.bound = budget.positions
        self.start = cursor.get("start")
        self.best = cursor.get("best", [])[: limit + 1]
        self.presentations = set()
        self.complete = "scan" not in cursor
        self.count = 0
        self.contributors = {}

    def observe(self, source, row):
        def visit(path, modified, revision, identity=None):
            key = _key(source, row, path, modified, identity)
            group = (source, tuple(row))
            self.contributors[group] = self.contributors.get(group, 0) + 1
            if key[1] not in self.presentations:
                self.count += 1
            if source == "presented":
                if len(self.presentations) < self.bound:
                    self.presentations.add(key[1])
                else:
                    self.complete = False
            if self.start and key <= self.start:
                return
            if any(entry[0] == key for entry in self.best):
                return
            self.best.append([key, source, row, revision])
            self.best.sort()
            del self.best[self.limit + 1 :]

        return visit


async def _current(request, store, query, terms, source, row, expected):
    """Reopen one contributing source once, independent of the number of page hits."""
    if query is not None:
        async with store._sf() as session:
            if not (await session.execute(query.where(and_(*(column == value for column, value in zip(query.selected_columns, row, strict=True)))))).first():
                return {}, 0
    items = {}
    count = 0

    def check(name, modified, observed, identity=None):
        nonlocal count
        count += 1
        key = tuple(_key(source, row, name, modified, identity))
        if expected.get(key) == observed:
            items[key] = _item(source, row, name, modified, observed)

    complete = await _scan(request, source, row, terms, check)
    return items, count if complete else None


async def matches(request, terms: tuple[str, ...], *, after, limit: int, defer=False):
    store = get_thread_store(request)
    if not isinstance(store, ThreadMetaRepository):
        raise HTTPException(501, "File search needs SQL storage")
    budget = await limits()
    cursor = after or {}
    if "scan" in cursor:
        # A client can ask for more on continuation. The preceding sources
        # only retained enough evidence for the original page.
        limit = min(limit, cursor["window"])
    rank = _Ranking(cursor, limit, budget)
    scan, last = cursor.get("scan", ["", ""])
    remaining = budget.batch
    queries = {name: query async for name, query in _sources(request, store)}
    if scan and scan not in queries:
        last = ""
    for source, query in queries.items():
        if scan and source != scan and scan in queries:
            continue
        scan = ""
        try:
            rows = await _batch(store, query, last, remaining + 1) if query is not None else [[]]
        except SQLAlchemyError:
            rank.complete = False
            last = ""
            continue
        for row in rows:
            if not remaining:
                # Keep even the largest protected position below the route's
                # cursor budget. A sparse scan can return a shorter page.
                window = min(limit, _PROGRESS_PAGE)
                return dict(items=[], total=None, coverage="partial", more=True, after=dict(start=rank.start, scan=[source, last], window=window, best=rank.best[: window + 1]))
            try:
                if not await _scan(request, source, row, terms, rank.observe(source, row)):
                    rank.complete = False
            except (HTTPException, Refusal) as error:
                if getattr(error, "status_code", getattr(error, "status", None)) not in (403, 404):
                    rank.complete = False
            except (AgentDenied, SQLAlchemyError, *_ERRORS):
                rank.complete = False
            if row:
                last = row[0]
                remaining -= 1
        last = ""
    # In grouped search, let the directory finish before reopening files.
    if defer:
        return rank
    return await confirm(request, terms, rank)


async def confirm(request, terms, rank, requirements=None, *, checks=None):
    store = get_thread_store(request)
    queries = {name: query async for name, query in _sources(request, store)}
    limit = rank.limit
    # A count is a disclosure too. Recheck even contributors below the cut.
    groups = {group: {} for group in rank.contributors} if rank.complete else {}
    for key, source, row, revision in rank.best:
        groups.setdefault((source, tuple(row)), {})[tuple(key)] = revision
    checked = {}
    for (source, row), expected in groups.items():
        if source not in queries:
            rank.complete = False
            continue
        try:
            live, count = await _current(request, store, queries[source], terms, source, row, expected)
            if count != rank.contributors.get((source, row)):
                rank.complete = False
            checked.update(live)
            if requirements is not None and queries[source] is not None and (live or count):
                requirements.setdefault(queries[source], set()).add(row)
            if checks is not None and (live or count):
                checks.append((source, row, expected, live, count))
        except (HTTPException, Refusal, SQLAlchemyError, *_ERRORS):
            rank.complete = False
    items = []
    more = False
    start = rank.start
    for entry in rank.best:
        current = checked.get(tuple(entry[0]))
        if current is None:
            rank.complete = False
            continue
        if len(items) >= limit:
            more = True
            break
        items.append(current)
        start = entry[0]
    if not rank.complete and len(rank.best) > limit and not more:
        more = True
        start = rank.best[-1][0]
    return dict(items=items, more=more, after=dict(start=start) if more else None, total=rank.count if rank.complete else None, coverage="complete" if rank.complete else "partial")


async def unchanged(request, terms, checks, *, counted):
    """Check only prior contributors after the SQL snapshot. Never add a new hit here."""
    store = get_thread_store(request)
    try:
        queries = {name: query async for name, query in _sources(request, store)}
        for source, row, expected, live, count in checks:
            if not live and not counted:
                continue
            if source not in queries:
                return False
            items, total = await _current(request, store, queries[source], terms, source, row, expected)
            if live != items or (counted and count != total):
                return False
    except (HTTPException, Refusal, AgentDenied, SQLAlchemyError, *_ERRORS):
        return False
    return True
