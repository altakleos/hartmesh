"""A company whose Slack app changes: a real database, made-up tokens and nobody asked outside.

People: dora and dan administer, ana does not. ``company`` runs on SQLite, and on PostgreSQL
where ``TEST_POSTGRES_URI`` names one. After each test it looks for tokens in every table, log
line and refusal.
"""

import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from test_channel_runtime_config_db_store import _cipher, _store

from app.channels import slack_app_changes as changes
from deerflow.config import channel_catalog
from deerflow.persistence.agents.sql import _build_engine
from deerflow.persistence.channel_app_tokens import ChannelAppTokenRow
from deerflow.persistence.channel_connections import ChannelConnectionRepository
from deerflow.persistence.channel_connections.model import ChannelConnectionRow, ChannelCredentialRow, ChannelOAuthStateRow
from deerflow.persistence.channel_leases import ChannelLeaseRow
from deerflow.persistence.channel_runtime_configs import ChannelRuntimeConfigRow
from deerflow.persistence.channel_runtime_configs.switches import ChannelSwitchRow
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.service_connections.model import ProviderAppRow
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow
from deerflow.persistence.user.model import UserRow
from support.postgres import asyncpg_test_url

TABLES = (ChannelAppTokenRow, ChannelConnectionRow, ChannelCredentialRow, ChannelOAuthStateRow, ChannelLeaseRow, ChannelRuntimeConfigRow, ChannelSwitchRow, ProviderAppRow, DisabledIdentityRow, RoleLimitRow, UserRow)
MARK = "made-up-token"
OWN = {"enabled": True, "bot_token": f"xoxb-own-{MARK}", "app_token": f"xapp-own-{MARK}"}
KEPT = {"bot_token": OWN["bot_token"], "app_token": OWN["app_token"]}
LATER = datetime.now(UTC) + timedelta(minutes=10)


def bot(team="T1", number=1):
    return changes.NewBot(f"xoxb-{team}-{number}-{MARK}", team, f"Workspace {team}", f"B{team}")


class Company:
    def __init__(self, engine, async_url):
        self.engine = engine
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        self.store = _store(self.sessions, cipher=_cipher())
        self.async_engine = create_async_engine(async_url, poolclass=NullPool)
        self.async_sessions = async_sessionmaker(self.async_engine, expire_on_commit=False)
        self.repo = ChannelConnectionRepository(self.async_sessions)
        self.said = []  # Every refusal, as anybody could read it.

    @property
    def postgres(self):
        return self.engine.dialect.name == "postgresql"

    @property
    def block(self):
        return self.store.get_provider_config("slack")

    @property
    def version(self):
        return self.store.versions().get("slack")

    @property
    def tokens(self):
        """What waits beside the block: purpose, workspace and token."""
        with self.sessions() as session:
            return sorted((row.purpose, row.team_id, self.store.unseal(row.token_enc)) for row in session.scalars(sa.select(ChannelAppTokenRow)))

    @property
    def accounts(self):
        with self.sessions() as session:
            return {row.id for row in session.scalars(sa.select(ChannelConnectionRow)) if row.status != "revoked"}

    @property
    def switched_on(self):
        with self.sessions() as session:
            row = session.get(ChannelSwitchRow, "slack")
            return row and (row.switched_on, row.actor)

    @property
    def choice(self):
        with self.sessions() as session:
            row = session.get(ProviderAppRow, changes.CHOICE)
            return row and (row.in_use, row.in_use_by)

    @property
    def codes(self):
        with self.sessions() as session:
            return set(session.scalars(sa.select(ChannelOAuthStateRow.owner_user_id).where(ChannelOAuthStateRow.consumed_at.is_(None))))

    def put(self, *rows):
        with self.sessions.begin() as session:
            for row in rows:
                session.merge(row)

    def account(self, name, team="T1", *, status="connected", provider="slack"):
        self.put(ChannelConnectionRow(id=name, owner_user_id=name, provider=provider, status=status, external_account_id="U" + name, workspace_id=team))

    def code(self, owner, code, provider="slack"):
        self.put(ChannelOAuthStateRow(state_hash=self.repo.hash_state(code), owner_user_id=owner, provider=provider, expires_at=LATER))

    def switch(self, on, actor="dan"):
        self.put(ChannelSwitchRow(provider="slack", switched_on=on, actor=actor, changed_at=datetime.now(UTC)))

    def change(self, model, **values):
        with self.sessions.begin() as session:
            session.execute(sa.update(model).values(**values))

    def contents(self):
        with self.engine.connect() as connection:
            return {model.__tablename__: sorted(repr(tuple(row)) for row in connection.execute(sa.select(model.__table__))) for model in TABLES}

    @contextmanager
    def refused(self, reason):
        with pytest.raises(changes.Refusal) as refusal:
            yield
        self.said.append(f"{refusal.value!r} {refusal.value} {refusal.value.detail} {refusal.value.extra}")
        assert refusal.value.reason == reason


@pytest.fixture(params=["sqlite", "postgres"])
def company(request, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(channel_catalog, "SLACK_APP_READY", True)
    caplog.set_level("DEBUG")
    uri = os.getenv("TEST_POSTGRES_URI")
    if request.param == "postgres":
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI")
        schema = "slack_change_" + uuid4().hex
        admin = sa.create_engine(make_url(uri).set(drivername="postgresql+psycopg"))
        with admin.begin() as connection:
            connection.execute(sa.schema.CreateSchema(schema))
        address = dsn_with_search_path(uri, schema)
        engine = _build_engine(make_url(address).set(drivername="postgresql+psycopg").render_as_string(hide_password=False))
        async_url = make_url(asyncpg_test_url(uri)).update_query_dict({}).set(drivername="postgresql+asyncpg")
        here = Company(engine, async_url)
        here.async_engine = create_async_engine(async_url, poolclass=NullPool, connect_args={"server_settings": {"search_path": schema}})
        here.async_sessions.configure(bind=here.async_engine)
    else:
        engine = _build_engine(f"sqlite:///{tmp_path / 'company.db'}")
        here = Company(engine, f"sqlite+aiosqlite:///{tmp_path / 'company.db'}")
        sa.event.listen(here.async_engine.sync_engine, "connect", lambda connection, _: connection.execute("PRAGMA busy_timeout=30000").close())
    for model in TABLES:
        model.__table__.create(engine)
    here.put(*(UserRow(id=person, email=f"{person}@example.test", system_role="user" if person == "ana" else "admin") for person in ("dora", "dan", "ana")))
    yield here
    shown = "".join([*map(str, here.contents().values()), caplog.text, *(str(record.args) for record in caplog.records), *here.said])
    engine.dispose()
    if request.param == "postgres":
        with admin.begin() as connection:
            connection.execute(sa.schema.DropSchema(schema, cascade=True))
        admin.dispose()
    assert MARK not in shown, "A token is readable in a table, a log line or a refusal."
