"""Stable synth chat order with live display and membership checks."""

import hashlib
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import delete, func, insert, literal, select
from starlette.requests import Request

from app.gateway.agent_conversations import require_conversation
from app.gateway.agent_discovery import _conversations, _date
from app.gateway.authz import require_permission
from app.gateway.colleague_reads import unread_in_view
from app.gateway.conversation_reader import default_history_hidden_run_ids, read_visible_message_page
from app.gateway.deps import get_run_event_store
from app.gateway.hidden_context import hide_context
from deerflow.agent_instances import conversation_people
from deerflow.config import discovery_limits
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow as Person
from deerflow.persistence.conversation_pages import Place, Walk
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.readers import one_moment
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow as Chat
from deerflow.persistence.thread_reads.colleagues import displayed_turn
from deerflow.persistence.thread_reads.sql import ThreadReadRepository
from deerflow.runtime.events.store.db import DbRunEventStore
from deerflow.utils.file_io import run_file_io


def restart():
    raise HTTPException(409, "Start the conversation list again.")


async def limits():
    try:
        return await run_file_io(discovery_limits.load)
    except (ValueError, RecursionError, OSError) as error:
        raise HTTPException(503, "Conversation paging is unavailable.") from error


def scope(request, instance_id):
    auth = request.state.auth
    fields = ["synth.chats.v1", instance_id, getattr(request.state, "auth_source", None), sorted(auth.permissions), getattr(auth.user, "system_role", None)]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


async def start(sf, reader, view, query, budget, now):
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository

    walk = Walk(id=uuid4().hex, user_id=reader, scope=view, expires=now + timedelta(seconds=budget.seconds), secret=Fernet.generate_key())
    async with sf.begin() as session:
        await SQLiteUserRepository.serialize_accounts(session)
        expired = select(Walk.id).where(Walk.expires <= now).order_by(Walk.expires).limit(budget.batch)
        excess = select(Walk.id).where(Walk.user_id == reader).order_by(Walk.expires.desc(), Walk.id).offset(budget.orders - 1)
        for old in (expired, excess):
            ids = list(await session.scalars(old))
            if ids:
                await session.execute(delete(Place).where(Place.walk.in_(ids)))
                await session.execute(delete(Walk).where(Walk.id.in_(ids)))
        session.add(walk)
        await session.flush()
        number = func.row_number().over(order_by=(Chat.updated_at.desc(), Chat.thread_id))
        source = query.with_only_columns(literal(walk.id), number, Chat.thread_id, Chat.incarnation, Person.participation_id, maintain_column_froms=True).limit(budget.positions + 1)
        await session.execute(insert(Place).from_select(["walk", "n", "thread_id", "incarnation", "participation"], source))
        if await session.scalar(select(Place.n).where(Place.walk == walk.id, Place.n > budget.positions)):
            raise HTTPException(503, "Conversation list exceeds the available space.")
        session.expunge(walk)
    return walk, 0


async def resume(sf, reader, view, cursor, now):
    async with sf() as session:
        walk = await session.get(Walk, cursor[:32])
    if not walk or walk.user_id != reader or walk.scope != view or walk.expires <= now:
        restart()
    try:
        from base64 import urlsafe_b64decode, urlsafe_b64encode

        if urlsafe_b64encode(urlsafe_b64decode(cursor[32:])).decode() != cursor[32:]:
            restart()
        cipher = Fernet(walk.secret)
        return walk, int(cipher.decrypt(cursor[32:].encode()))
    except (ValueError, InvalidToken):
        restart()


def text(message, thread, limit):
    from app.gateway.search_corpus import visible_search_text

    shown = visible_search_text(message, thread_id=thread)
    return shown[1][:limit] if shown else ""


def _displayed(row):
    return displayed_turn(row.get("content"), row.get("metadata"))


@require_permission("runs", "read", owner_check=True, require_existing=True)
async def _admit(request, thread_id):
    if not await require_conversation(request, thread_id):
        raise HTTPException(404, "Conversation unavailable")
    return get_run_event_store(request)


async def _run_versions(session, ids):
    # Edits and regenerations can change visibility without changing the journal.
    if not ids:
        return {}
    source = RunRow.metadata_json["regenerate_from_run_id"].as_string()
    query = select(RunRow.thread_id, func.max(RunRow.change_seq), func.count()).where(RunRow.thread_id.in_(ids), source.is_not(None), source != "").group_by(RunRow.thread_id)
    return {thread: (version, count) for thread, version, count in await session.execute(query)}


@asynccontextmanager
async def _snapshot(sf, manager, ids):
    """Keep the feed's replay decisions consistent with the page's SQL snapshot.

    The manager combines live overrides with committed replays. Check both
    across that lookup. Never hold a SQL connection while the manager reads.
    """
    for _ in range(2):
        async with sf() as session:
            versions = await _run_versions(session, ids)
        live = await manager.live_search_replays(ids) if ids else {}
        hidden = {thread: await default_history_hidden_run_ids(manager, thread, user_id=None) for thread in ids}
        if ids and live != await manager.live_search_replays(ids):
            continue
        async with one_moment(sf) as session:
            if versions == await _run_versions(session, ids):
                yield session, hidden
                return
    raise HTTPException(503, "Conversation history changed. Retry this page.")


async def _preview(session, thread, hidden):
    """Read only the newest displayed turn in this page's snapshot."""
    base = select(RunEventRow).where(RunEventRow.thread_id == thread, RunEventRow.category == "message").order_by(RunEventRow.seq.desc()).limit(32)
    query = base
    while True:
        batch = (await session.scalars(query)).all()
        for event in batch:
            if event.run_id not in hidden:
                row = DbRunEventStore._row_to_dict(event)
                if _displayed(row):
                    return [row]
        if len(batch) < 32:
            return []
        query = base.where(RunEventRow.seq < batch[-1].seq)


async def _transcripts(request, ids):
    # Complete per-thread admission before opening the final SQL snapshot.
    admitted = {}
    for thread in ids:
        child = Request({**request.scope, "state": dict(request.scope["state"])})
        try:
            store = await _admit(child, thread)
            if isinstance(store, DbRunEventStore):
                admitted[thread] = (child, None)
            else:
                rows, _ = await read_visible_message_page(event_store=store, run_manager=request.app.state.run_manager, thread_id=thread, user_id=None, limit=1, message_filter=_displayed)
                admitted[thread] = (child, rows)
        except HTTPException as exc:
            if exc.status_code not in {403, 404, 501, 503}:
                raise
    return admitted


async def require_session(request, session, reader):
    from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
    from deerflow.persistence.user.model import UserRow

    if getattr(request.state, "auth_source", None) == AUTH_SOURCE_SESSION:
        version = await session.scalar(select(UserRow.token_version).where(UserRow.id == reader, UserRow.released_at.is_(None)))
        if version is None or version != getattr(request.state.user, "token_version", None):
            raise HTTPException(401, "Please sign in again")


async def page(request, service, actor, instance_id, body):
    state = request.app.state
    authority = getattr(state, "agent_conversations", None)
    if authority is None:
        raise HTTPException(501, "Conversation paging requires persistent storage.")
    budget = await limits()
    await service.get(actor=actor, instance_id=instance_id)
    reader = actor.subject_id
    size = body.limit or budget.page
    sf = service._sf
    async with sf() as session:
        await require_session(request, session, reader)
    view = scope(request, instance_id)
    query = _conversations(instance_id).join(Person, (Person.thread_id == Chat.thread_id) & (Person.user_id == reader)).where(Person.left_at.is_(None))

    async def current():
        return query.where(await authority.clause(reader, assignments=False))

    now = datetime.now(UTC)
    if body.cursor is None:
        walk, after = await start(sf, reader, view, await current(), budget, now)
    else:
        walk, after = await resume(sf, reader, view, body.cursor, now)

    async def ordered():
        return (
            (await current())
            .join(Place, (Place.thread_id == Chat.thread_id) & (Place.walk == walk.id))
            .where(Place.n > after, Place.incarnation.is_not_distinct_from(Chat.incarnation), Place.participation.is_not_distinct_from(Person.participation_id))
            .add_columns(Place.n)
            .order_by(Place.n)
            .limit(size + 1)
        )

    initial = await ordered()
    async with sf() as session:
        candidates = (await session.execute(initial)).all()
    ids = [chat.thread_id for chat, _, _ in candidates[:size]]
    running = {thread: await state.run_manager.has_inflight(thread) for thread in ids}
    repo = getattr(state, "thread_read_repo", None)
    work = await repo.unread_thread_ids(user_id=reader, thread_ids=ids) if repo and ids else None
    admitted = await _transcripts(request, ids)
    sql_ids = [thread for thread, (_, rows) in admitted.items() if rows is None]
    await service.get(actor=actor, instance_id=instance_id)
    final = await ordered()
    result = []
    async with _snapshot(sf, state.run_manager, sql_ids) as (session, hidden):
        await require_session(request, session, reader)
        if not await session.get(Walk, walk.id) or datetime.now(UTC) >= walk.expires:
            restart()
        people = await conversation_people.current_by_thread(session, ids)
        for chat, requester, _ in await session.execute(final):
            thread = chat.thread_id
            if thread not in running:
                continue
            preview, mark = "", None
            if thread in admitted:
                child, rows = admitted[thread]
                if rows is None:
                    rows = await _preview(session, thread, hidden[thread])
                    if isinstance(repo, ThreadReadRepository):
                        mark = await unread_in_view(session, thread, reader, hidden[thread])
                visible = hide_context(child, thread, rows)
                if visible:
                    preview = text(visible[-1], thread, budget.preview)
            result.append(
                dict(
                    thread_id=thread,
                    requester_id=requester,
                    title=chat.display_name,
                    updated_at=_date(chat.updated_at),
                    participant_count=len(people[thread]),
                    participant_ids=people[thread][:3],
                    work_unread=thread in work if work is not None else None,
                    running=running[thread],
                    preview=preview,
                    colleague_unread=mark,
                )
            )
    token = None
    if len(candidates) > size:
        token = walk.id + Fernet(walk.secret).encrypt(str(candidates[size - 1].n).encode()).decode()
    return dict(conversations=result, cursor=token)
