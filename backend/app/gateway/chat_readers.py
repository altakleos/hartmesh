"""Whether anybody but its owner can read a chat."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from deerflow.access import conversations as conversations_access
from deerflow.persistence.agent_instances.model import AgentConversationRow
from deerflow.persistence.channel_connections.model import ChannelConversationRow
from deerflow.persistence.channel_thread_bindings.model import ChannelThreadBindingRow
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.shared_publications.model import SharedPublicationRow
from deerflow.persistence.thread_shares.model import ThreadShareRow

logger = logging.getLogger(__name__)


async def nobody_else_reads(app: Any, thread_id: str, user_id: str) -> bool:
    """Whether this is a chat of this person's own that no other way leads into.

    Others read a synth's conversation, a chat that a chat app carries (whoever is
    in the group there), and a copy that was shared and not taken back. A chat
    that isn't found as this person's own, or can't be looked at, counts as read
    by others.
    """
    try:
        return await _nobody_else_reads(app, thread_id, user_id)
    except Exception:
        logger.warning("Could not tell who else reads a chat; it counts as read by others", exc_info=True)
        return False


async def _nobody_else_reads(app: Any, thread_id: str, user_id: str) -> bool:
    # Loaded with the routes; at the top it would go in a circle through the start of runs.
    from app.gateway.conversation_snapshots import MANIFEST_SOURCE

    chat = await app.state.thread_store.get(thread_id, user_id=user_id)
    if not chat or not conversations_access.record_of(chat, user_id):
        return False
    # A chat app marks its chats, and the mark stays when the app's own records of it are gone.
    if (chat.get("metadata") or {}).get("channel_source"):
        return False
    sessions = get_session_factory()
    if sessions is None:
        # Without a database there is nothing that could be shared, and no synth.
        return True
    ways = (
        select(AgentConversationRow.thread_id).where(AgentConversationRow.thread_id == thread_id),
        select(ChannelConversationRow.thread_id).where(ChannelConversationRow.thread_id == thread_id),
        select(ChannelThreadBindingRow.thread_id).where(ChannelThreadBindingRow.thread_id == thread_id),
        select(ThreadShareRow.thread_id).where(ThreadShareRow.thread_id == thread_id, ThreadShareRow.revoked_at.is_(None)),
        # A single file from the chat, shared by itself, shows nobody the chat.
        select(SharedPublicationRow.from_thread_id).where(SharedPublicationRow.from_thread_id == thread_id, SharedPublicationRow.from_path == MANIFEST_SOURCE, SharedPublicationRow.removed_at.is_(None)),
    )
    async with sessions() as session:
        for way in ways:
            if await session.scalar(way.limit(1)) is not None:
                return False
    return True
