"""Disposable SQL backends for Telegram repository tests; no runtime bootstrap."""

import asyncio
import os
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, delete, event, func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.telegram_bots.config import TelegramBotsConfig
from app.telegram_bots.links import BotLinkRepository
from app.telegram_bots.settings import SettingsRepository
from deerflow.agent_instances.contract import DefinitionSnapshot
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.base import Base
from deerflow.persistence.channel_connections.model import ChannelConnectionRow, ChannelConversationRow, ChannelCredentialRow, ChannelOAuthStateRow
from deerflow.persistence.channel_connections.sql import ChannelConnectionRepository
from deerflow.persistence.telegram_bots import model

TABLES = [
    ChannelConnectionRow.__table__,
    ChannelConversationRow.__table__,
    ChannelCredentialRow.__table__,
    ChannelOAuthStateRow.__table__,
    *(row.__table__ for row in vars(model).values() if isinstance(row, type) and row.__module__ == model.__name__ and hasattr(row, "__table__")),
]


@cache
def _empty_sqlite_schema() -> bytes:
    """Build the schema once per worker. No connection or writable file is shared."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / "schema.sqlite"
        engine = create_engine(f"sqlite:///{path}")
        try:
            # Use the default rollback journal for the seed so the committed
            # schema lives entirely in the file. Each test enables WAL below.
            with engine.begin() as connection:
                connection.exec_driver_sql("BEGIN")
                Base.metadata.create_all(connection, tables=TABLES, checkfirst=False)
        finally:
            engine.dispose()
        return path.read_bytes()


def _prepare_sqlite(path):
    path.write_bytes(_empty_sqlite_schema())


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def db(request, tmp_path):
    schema = "telegram_links_" + uuid4().hex
    admin = None
    if request.param == "postgres":
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("TEST_POSTGRES_URI is not configured")
        uri = make_url(uri).set(drivername="postgresql+asyncpg")
        ssl = {"ssl": False} if uri.query.get("sslmode") == "disable" else {}
        uri = uri.difference_update_query(["sslmode"])
        admin = create_async_engine(uri, connect_args=ssl)
        async with admin.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_async_engine(uri, connect_args={**ssl, "server_settings": {"search_path": schema}})
    else:
        await asyncio.to_thread(_prepare_sqlite, tmp_path / "telegram.sqlite")
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'telegram.sqlite'}", connect_args={"timeout": 30})

        @event.listens_for(engine.sync_engine, "connect")
        def pragmas(connection, record):
            # Production's pragmas, so a commit costs here what it costs there
            # and a slow disk does not decide how long these tests take.
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=30000")

    try:
        if request.param == "postgres":
            # The schema above was just created exclusively for this test.
            # Avoid a catalog round trip for every table before creating it.
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all, tables=TABLES, checkfirst=False)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        config = TelegramBotsConfig()
        connections = ChannelConnectionRepository(sessions)
        yield SimpleNamespace(
            engine=engine,
            sessions=sessions,
            connections=connections,
            config=config,
            settings=SettingsRepository(sessions, config),
            links=BotLinkRepository(sessions, connections, config),
            dialect=request.param,
            hold=hold,
            hold_every=hold_every,
            access_lost=access_lost,
        )
    finally:
        await engine.dispose()
        if admin is not None:
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            await admin.dispose()


async def hold(session, instance_id, user_id, held, *, next_owner=None):
    """Give one person ``"owner"``, ``"shared"`` or no access; a synth they stop owning goes to the next owner, if any."""
    row, shared = await session.get(AgentInstanceRow, instance_id), await session.get(AgentInstanceGrantRow, (instance_id, user_id))
    if held == "shared" and shared is None:
        session.add(AgentInstanceGrantRow(instance_id=instance_id, user_id=user_id))
    elif held != "shared" and shared is not None:
        await session.delete(shared)
    if held == "owner":
        row.owner_id, row.previous_owner_id, row.ownerless_since, row.ownerless_reason = user_id, None, None, None
    elif row.owner_id == user_id and next_owner is not None:
        row.owner_id = next_owner
    elif row.owner_id == user_id:
        row.owner_id, row.previous_owner_id, row.ownerless_since, row.ownerless_reason = None, user_id, datetime.now(UTC), "account-off"
    await session.flush()


async def unbind(session, thread_id):
    """Take a conversation's binding to its synth away, with the people in it."""
    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow

    await session.execute(delete(AgentConversationParticipantRow).where(AgentConversationParticipantRow.thread_id == thread_id))
    await session.execute(delete(AgentConversationRow).where(AgentConversationRow.thread_id == thread_id))


def access_lost():
    """The statement that takes every owner's synth away from them."""
    return update(AgentInstanceRow).values(owner_id=None, previous_owner_id=func.coalesce(AgentInstanceRow.owner_id, AgentInstanceRow.previous_owner_id), ownerless_since=datetime.now(UTC), ownerless_reason="account-off", sharing="shared")


async def hold_every(session, user_id, held):
    """``hold`` for every synth the test has."""
    for identity in list(await session.scalars(select(AgentInstanceRow.id))):
        await hold(session, identity, user_id, held)


async def add_link(db, *, owner="owner-a", bot=9_000_000_001, target=None, **kwargs):
    await db.settings.ensure(owner, timezone="America/New_York", locale="en-US")
    return await db.links.add(
        owner_user_id=owner,
        agent_kind="custom_agent",
        agent_ref=target or f"target-{bot}",
        bot_id=bot,
        bot_username=f"fixture_{bot}_bot",
        encrypted_token=f"wrapped-fixture-{bot}",
        actor_id=owner,
        **kwargs,
    )


async def rows(db, cls):
    async with db.sessions() as session:
        return list((await session.execute(select(cls))).scalars())


def employee_definition_row(owner_id):
    snapshot = DefinitionSnapshot.capture(owner_id=owner_id, config={"name": "telegram-employee"}, soul="")
    return AgentDefinitionRevisionRow(revision=snapshot.revision, owner_id=snapshot.owner_id, config=snapshot.config, soul=snapshot.soul)


def code_of(connect):
    from urllib.parse import parse_qs, urlsplit

    return parse_qs(urlsplit(connect.url).query)["start"][0]


def welcome(key="hello.custom_agent"):
    return [{"source_ref": {"key": key, "values": {"product": "HartMesh"}}}, {"source_ref": {"key": "hello.privacy", "values": {}}, "silent": True}]


async def bind_link(db, link, *, account=7_000_000_001, message=101, update=201):
    code = code_of(await db.links.mint_code(link))
    return await db.links.bind(
        await db.links.get(link.id),
        telegram_user_id=account,
        chat_id=account,
        first_name="Fixture",
        username="fixture_person",
        code=code,
        start_identity={"update_id": update, "message_id": message, "chat_id": account},
        hello_parts=welcome(),
    )
