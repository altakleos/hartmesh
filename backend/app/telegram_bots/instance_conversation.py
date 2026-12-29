"""The conversation a chat with a synth is in, for a file that arrives before any message does."""

import hashlib
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite

from app.telegram_bots.authority import AuthorityUnavailable
from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence.channel_connections.model import ChannelConversationRow
from deerflow.spaces.contract import PrincipalRef


def _chat(link, topic):
    return (
        ChannelConversationRow.connection_id == link.connection_id,
        ChannelConversationRow.external_conversation_id == str(link.chat_id),
        ChannelConversationRow.external_topic_id == (str(topic) if topic is not None else ""),
    )


async def _mapped(session, link, topic):
    row = await session.scalar(select(ChannelConversationRow).where(*_chat(link, topic)).execution_options(populate_existing=True))
    if row is not None and (row.owner_user_id != link.owner_user_id or row.provider != "telegram"):
        raise AuthorityUnavailable
    return row


async def conversation_for(authority, link, topic=None) -> str:
    """The chat's conversation with its synth; the first file of a chat starts it, as a first message does."""
    conversations = getattr(authority.app.state, "agent_conversations", None)
    if conversations is None or link.agent_kind != "instance":
        raise AuthorityUnavailable
    person = PrincipalRef("human", link.owner_user_id)
    sessions = authority.links.session_factory
    for _ in range(3):
        async with sessions() as session:
            mapped = await _mapped(session, link, topic)
        known = mapped.thread_id if mapped is not None else None
        if known is not None and await conversations.binding(known) == link.agent_ref and await conversations.allowed(actor=person, thread_id=known):
            return known
        basis = f"{link.id}:{link.binding_generation}:{topic}:{known}"
        identity = hashlib.sha256(basis.encode()).hexdigest()[:32]
        metadata = {"channel_source": {"type": "im_channel", "provider": "telegram", "connection_id": link.connection_id}}
        try:
            await conversations.create(actor=person, instance_id=link.agent_ref, kind="telegram", thread_id=identity, creation_id=identity, metadata=metadata, starts_empty=True)
        except AgentDenied:
            # The one this chat would start was started and deleted before.
            identity = uuid4().hex
            await conversations.create(actor=person, instance_id=link.agent_ref, kind="telegram", thread_id=identity, creation_id=identity, metadata=metadata, starts_empty=True)
        async with sessions.begin() as session:
            row = await session.scalar(select(ChannelConversationRow).where(*_chat(link, topic)).with_for_update())
            if row is None:
                insert = (postgresql if session.get_bind().dialect.name == "postgresql" else sqlite).insert(ChannelConversationRow)
                await session.execute(
                    insert.values(
                        id=uuid4().hex,
                        connection_id=link.connection_id,
                        owner_user_id=link.owner_user_id,
                        provider="telegram",
                        external_conversation_id=str(link.chat_id),
                        external_topic_id=str(topic) if topic is not None else "",
                        thread_id=identity,
                    ).on_conflict_do_nothing(index_elements=["connection_id", "external_conversation_id", "external_topic_id"])
                )
            elif row.thread_id == known:
                row.id, row.thread_id = uuid4().hex, identity
    raise AuthorityUnavailable
