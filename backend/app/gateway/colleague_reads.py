"""Private read evidence for the newest page of a synth conversation."""

import base64
import hashlib
import hmac
import json

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import select, text

from app.gateway.agent_conversations import require_conversation
from app.gateway.auth.config import existing_signing_key
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.conversation_reader import history_visibility
from deerflow.access import conversations
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow as Participant
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_reads.colleagues import displayed_turn, latest_change, replay_versions
from deerflow.persistence.thread_reads.sql import ThreadReadRepository
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.events.store.db import DbRunEventStore


async def unread(request, thread_id, user_id):
    """Caller has admitted this participant to the transcript. None means no evidence."""
    state = request.app.state
    store = getattr(state, "run_event_store", None)
    if not isinstance(store, DbRunEventStore) or not isinstance(getattr(state, "thread_read_repo", None), ThreadReadRepository):
        return None
    hidden = await history_visibility(state.run_manager, thread_id, user_id=None)
    async with store._sf() as session:
        return await unread_in_view(session, thread_id, user_id, hidden)


async def unread_in_view(session, thread_id, user_id, hidden):
    seen = await session.scalar(select(Participant.seen_message_seq).where(Participant.thread_id == thread_id, conversations.participant(Participant, user_id)))
    if seen is None:
        return None
    return await _latest(session, thread_id, user_id, seen, hidden) > seen


async def _latest(session, thread_id, user_id, seen, hidden):
    """Only an eligible contribution can move its clock, never the reader's own run."""
    base = select(RunEventRow).where(RunEventRow.thread_id == thread_id, RunEventRow.colleague_seq > seen, ~conversations.requested_by(RunEventRow, user_id))
    query = base
    while True:
        batch = (await session.scalars(query.order_by(RunEventRow.colleague_seq.desc(), RunEventRow.seq.desc()).limit(32))).all()
        excluded = await hidden((row.run_id for row in batch), session=session)
        for row in batch:
            if row.run_id not in excluded and displayed_turn(DbRunEventStore._row_to_dict(row)["content"], row.event_metadata):
                return row.colleague_seq
        if len(batch) < 32:
            return seen
        last = batch[-1]
        query = base.where(
            (RunEventRow.colleague_seq < last.colleague_seq) | ((RunEventRow.colleague_seq == last.colleague_seq) & (RunEventRow.seq < last.seq)),
        )


def _cipher():
    key = existing_signing_key()
    if not key:
        raise HTTPException(503, "Read positions are unavailable")
    return Fernet(base64.urlsafe_b64encode(hmac.digest(key.encode(), b"conversation-view-v1", hashlib.sha256)))


async def _reader(request, thread_id):
    state = request.app.state
    if not await require_conversation(request, thread_id):
        raise HTTPException(404, "Conversation unavailable")
    if request.state.auth_source != AUTH_SOURCE_SESSION:
        raise HTTPException(403, "Sign in to read this conversation")
    if not isinstance(getattr(state, "thread_read_repo", None), ThreadReadRepository) or not isinstance(getattr(state, "run_event_store", None), DbRunEventStore):
        raise HTTPException(501, "Read positions require SQL history")
    return str(request.state.user.id)


async def _scope(request, session, thread_id, user_id):
    # Same lock order as leaving, removing or adding somebody.
    thread = await session.get(ThreadMetaRow, thread_id, with_for_update=True)
    authority = request.app.state.agent_conversations
    if not thread or not await authority.locked_permission(session, thread_id, user_id):
        raise HTTPException(404, "Conversation unavailable")
    participant = await session.scalar(select(Participant).where(Participant.thread_id == thread_id, conversations.participant(Participant, user_id)).with_for_update())
    if not participant or not thread.incarnation:
        raise HTTPException(409, "Conversation position unavailable")
    version = await session.scalar(select(UserRow.token_version).where(UserRow.id == user_id))
    if version is None or version != getattr(request.state.user, "token_version", None):
        raise HTTPException(401, "Please sign in again")
    return [thread_id, thread.incarnation, user_id, participant.participation_id], participant


async def position(request, thread_id):
    """Capture the read position before opening the newest page."""
    user_id = await _reader(request, thread_id)
    hidden = await history_visibility(request.app.state.run_manager, thread_id, user_id=None)
    async with request.app.state.thread_read_repo._sf.begin() as session:
        scope, participant = await _scope(request, session, thread_id, user_id)
        change = await latest_change(session, thread_id, user_id)
        seq = await _latest(session, thread_id, user_id, participant.seen_message_seq, hidden)
        return scope, _cipher().encrypt(json.dumps([scope, seq, change]).encode()).decode()


async def confirm_view(request, thread_id, expected, rows):
    """Confirm participation and every original journal row after enrichment.

    A regeneration can hide a message without replacing its journal row.
    New replies alone do not invalidate the view or advance its read position.
    """
    user_id = await _reader(request, thread_id)
    state = request.app.state
    sf = state.thread_read_repo._sf
    async with sf() as session:
        versions = await replay_versions(session, [thread_id])
    live = await state.run_manager.live_search_replays([thread_id])
    hidden = await history_visibility(state.run_manager, thread_id, user_id=None)
    changed = HTTPException(409, "Please reopen this conversation")
    if live != await state.run_manager.live_search_replays([thread_id]):
        raise changed
    async with sf.begin() as session:
        scope, _ = await _scope(request, session, thread_id, user_id)
        if scope != expected or versions != await replay_versions(session, [thread_id]):
            raise changed
        if await hidden((row["run_id"] for row in rows), session=session):
            raise changed
        query = select(RunEventRow).where(RunEventRow.thread_id == thread_id, RunEventRow.seq.in_([row["seq"] for row in rows])).order_by(RunEventRow.seq)
        current = await session.scalars(query)
        if [DbRunEventStore._row_to_dict(row) for row in current] != rows:
            raise changed


async def acknowledge(request, thread_id, token):
    user_id = await _reader(request, thread_id)
    try:
        raw = base64.urlsafe_b64decode(token)
        if base64.urlsafe_b64encode(raw).decode() != token:
            raise ValueError
        expected, seq, change = json.loads(_cipher().decrypt(token.encode()))
    except (InvalidToken, ValueError) as exc:
        raise HTTPException(400, "Invalid read position") from exc
    repo = request.app.state.thread_read_repo
    async with repo._sf.begin() as session:
        if session.get_bind().dialect.name == "sqlite":
            await session.execute(text("BEGIN IMMEDIATE"))
        scope, row = await _scope(request, session, thread_id, user_id)
        if expected != scope:
            raise HTTPException(400, "Invalid read position")
        if row.seen_message_seq < seq:
            row.seen_message_seq = seq
            row.colleague_version += 1
        colleague_version = row.colleague_version
        await repo.advance(session, user_id=user_id, thread_id=thread_id, seen=change)
    return {"read_version": await repo.read_version(user_id=user_id), "colleague_version": colleague_version}
